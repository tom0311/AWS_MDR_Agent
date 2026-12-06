"""Property 16: 审批一次性消费 (task 20.4).

Validates: Requirements 11.3
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import boto3
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from mdr_core.context import RequestContext
from mdr_core.errors import UnauthorizedError
from tools.approval_service import FRONTEND_CHANNEL, ApprovalService, Approver, RequestOrigin

TABLE = "MDR-AgentApprovals"
T0 = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
DEP = "deploy-123456789012-us-east-1"


class _AtomicItemTable:
    """moto does not lock between the condition check and the write of ``update_item``;
    real DynamoDB evaluates both atomically per item. Serialising the moto call emulates
    that guarantee (same approach as tests/agent/test_limits.py) while callers still run
    concurrently."""

    _lock = threading.Lock()

    def __init__(self, table):
        self._table = table

    def update_item(self, **kw):
        with self._lock:
            return self._table.update_item(**kw)

    def __getattr__(self, name):
        return getattr(self._table, name)


class _AtomicResource:
    def __init__(self):
        self._r = boto3.resource("dynamodb", region_name="us-east-1")

    def Table(self, name):  # noqa: N802 - boto3 API name
        return _AtomicItemTable(self._r.Table(name))


@pytest.fixture
def table(moto_aws):
    boto3.resource("dynamodb", region_name="us-east-1").create_table(
        TableName=TABLE, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "approvalId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "approvalId", "AttributeType": "S"}])


@settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(workers=st.integers(2, 16), callers=st.integers(2, 24))
def test_exactly_one_concurrent_consume_succeeds(table, workers, callers):
    records: list[dict] = []
    svc = ApprovalService(_AtomicResource, TABLE, clock=lambda: T0, audit=records.append)
    ctx = RequestContext(actorId="alice", sessionId="s-1")
    args = {"deploymentId": DEP, "phase": "p1"}
    a = svc.create_pending(ctx=ctx, tool_name="deploy_phase", args=args, risk="CHANGE")
    svc.approve(a.approvalId, origin=RequestOrigin(FRONTEND_CHANNEL), approver=Approver("op", "MdrOperator"))
    records.clear()

    def one(_):
        try:
            svc.verify_and_consume(a.approvalId, ctx=ctx, tool_name="deploy_phase", args=args, stage="PRIMARY")
            return True
        except UnauthorizedError:
            return False

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, range(callers)))
    assert results.count(True) == 1
    denied = [r["reason"] for r in records if r["event"] == "approval_denied"]
    assert denied == ["ALREADY_USED"] * (callers - 1)
    item = boto3.resource("dynamodb", region_name="us-east-1").Table(TABLE).get_item(
        Key={"approvalId": a.approvalId})["Item"]
    assert item["status"] == "USED"
