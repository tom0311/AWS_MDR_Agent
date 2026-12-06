from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import boto3
import pytest

from agent.limits import DailyUsage, LimitExceeded, LimitSettings, ToolCallCounter
from mdr_core.errors import ConfigError, ErrorCode

TABLE = "MDR-AgentUsage"
T0 = datetime(2026, 1, 10, 23, 59, 0, tzinfo=timezone.utc)


def make_table():
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    ddb.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                     KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                     AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}])
    return ddb


def factory():
    return boto3.resource("dynamodb", region_name="us-east-1")


# ── settings ────────────────────────────────────────────────────────────────

def test_settings_defaults():
    s = LimitSettings.from_env({})
    assert (s.max_tool_calls, s.max_tokens, s.daily_invocations) == (20, 4096, 200)
    assert s.model_id == "us.anthropic.claude-sonnet-4-6"
    assert s.usage_table == "MDR-AgentUsage"


def test_settings_from_env():
    s = LimitSettings.from_env({"MDR_AGENT_MAX_TOOL_CALLS": "5", "MDR_AGENT_MAX_TOKENS": "100",
                                "MDR_AGENT_DAILY_INVOCATIONS": "7", "MDR_AGENT_MODEL_ID": "m",
                                "MDR_AGENT_USAGE_TABLE": "T"})
    assert (s.max_tool_calls, s.max_tokens, s.daily_invocations, s.model_id, s.usage_table) == (5, 100, 7, "m", "T")


@pytest.mark.parametrize("name", ["MDR_AGENT_MAX_TOOL_CALLS", "MDR_AGENT_MAX_TOKENS", "MDR_AGENT_DAILY_INVOCATIONS"])
@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5"])
def test_settings_reject_invalid(name, value):
    with pytest.raises(ConfigError):
        LimitSettings.from_env({name: value})


# ── tool call counter ───────────────────────────────────────────────────────

def test_counter_boundaries():
    c = ToolCallCounter(3)
    for _ in range(3):
        c.record()
    with pytest.raises(LimitExceeded) as e:
        c.record()
    assert e.value.limit == "tool_calls"
    assert e.value.details == {"limit": "tool_calls"}
    assert e.value.code == ErrorCode.LIMIT_EXCEEDED
    with pytest.raises(LimitExceeded):
        c.record()


def test_counter_rejects_non_positive():
    with pytest.raises(ValueError):
        ToolCallCounter(0)


# ── daily usage ─────────────────────────────────────────────────────────────

def test_200_succeed_201st_refused(moto_aws):
    make_table()
    u = DailyUsage(factory, TABLE, lambda: T0)
    for _ in range(200):
        u.consume("alice")
    with pytest.raises(LimitExceeded) as e:
        u.consume("alice")
    assert e.value.limit == "daily_invocations"
    u.consume("bob")  # other actors are independent


def test_item_shape_and_ttl(moto_aws):
    ddb = make_table()
    DailyUsage(factory, TABLE, lambda: T0).consume("alice")
    item = ddb.Table(TABLE).get_item(Key={"pk": "alice#2026-01-10"})["Item"]
    assert item["count"] == 1
    assert int(item["expiresAt"]) == int((T0 + timedelta(days=2)).timestamp())


class _AtomicItemTable:
    """moto does not lock between the condition check and the write of ``update_item``
    (it over-admits under threads); real DynamoDB evaluates both atomically per item.
    Serialising the moto call emulates that guarantee while the 250 callers still run
    concurrently through ``DailyUsage``."""

    _lock = threading.Lock()

    def __init__(self, table):
        self._table = table

    def update_item(self, **kw):
        with self._lock:
            return self._table.update_item(**kw)


class _AtomicResource:
    def __init__(self):
        self._r = factory()

    def Table(self, name):  # noqa: N802 - boto3 API name
        return _AtomicItemTable(self._r.Table(name))


def test_concurrent_250_exactly_200(moto_aws):
    make_table()
    u = DailyUsage(_AtomicResource, TABLE, lambda: T0)

    def one(_):
        try:
            u.consume("alice")
            return True
        except LimitExceeded as e:
            assert e.limit == "daily_invocations"
            return False

    with ThreadPoolExecutor(max_workers=32) as pool:
        results = list(pool.map(one, range(250)))
    assert sum(results) == 200


def test_missing_table_refused(moto_aws):
    with pytest.raises(LimitExceeded) as e:
        DailyUsage(factory, TABLE, lambda: T0).consume("alice")
    assert e.value.limit == "usage_unavailable"


def test_factory_error_refused():
    def boom():
        raise ConnectionError("down")

    with pytest.raises(LimitExceeded) as e:
        DailyUsage(boom, TABLE, lambda: T0).consume("alice")
    assert e.value.limit == "usage_unavailable"


@pytest.mark.parametrize("actor", ["", "   "])
def test_empty_actor_refused(moto_aws, actor):
    make_table()
    with pytest.raises(LimitExceeded):
        DailyUsage(factory, TABLE, lambda: T0).consume(actor)


def test_day_rollover_resets(moto_aws):
    make_table()
    now = [T0]
    u = DailyUsage(factory, TABLE, lambda: now[0], limit=2)
    u.consume("alice")
    u.consume("alice")
    with pytest.raises(LimitExceeded):
        u.consume("alice")
    now[0] = T0 + timedelta(minutes=2)  # next UTC day
    u.consume("alice")
    u.consume("alice")
    with pytest.raises(LimitExceeded):
        u.consume("alice")


def test_day_boundary_uses_utc(moto_aws):
    ddb = make_table()
    tz = timezone(timedelta(hours=8))
    DailyUsage(factory, TABLE, lambda: datetime(2026, 1, 11, 7, 0, tzinfo=tz)).consume("a")  # 23:00 UTC Jan 10
    assert "Item" in ddb.Table(TABLE).get_item(Key={"pk": "a#2026-01-10"})


def test_limit_exceeded_envelope_is_429_with_limit_detail():
    from mdr_core.errors import to_error_envelope

    status, body = to_error_envelope(LimitExceeded("daily_invocations"), "r")
    assert status == 429 and body["code"] == "LIMIT_EXCEEDED"
    assert body["details"] == {"limit": "daily_invocations"}
