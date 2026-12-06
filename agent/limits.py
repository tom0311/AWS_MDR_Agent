"""Deterministic invocation limits (Requirements 10.10-10.12, design §12 D2).

* ``LimitSettings``: limit values and model id from environment, defaults per design.
* ``ToolCallCounter``: per-turn tool call cap.
* ``DailyUsage``: per-actor daily ``/invocations`` cap using an atomic conditional ``ADD``
  on ``MDR-AgentUsage``. Any failure to reach the table refuses the call (fail closed).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from mdr_core.errors import ConfigError, ErrorCode, MdrError

DEFAULT_MODEL_ID = "us.anthropic.claude-sonnet-4-6"
DEFAULT_USAGE_TABLE = "MDR-AgentUsage"

_MESSAGES = {
    "tool_calls": "本轮工具调用次数已达上限，已停止本轮处理。请缩小问题范围后重试。",
    "daily_invocations": "今日调用次数已达上限，请明天再试。",
    "usage_unavailable": "调用计数服务暂不可用，本次请求已被拒绝，请稍后重试。",
}


class LimitExceeded(MdrError):
    """A limit was hit or could not be checked.

    ``limit`` is ``tool_calls``, ``daily_invocations`` or ``usage_unavailable``; it is returned
    as ``details["limit"]`` with code LIMIT_EXCEEDED (HTTP 429, Req 10.11).
    """

    code = ErrorCode.LIMIT_EXCEEDED

    def __init__(self, limit: str):
        self.limit = limit
        super().__init__(_MESSAGES.get(limit, _MESSAGES["usage_unavailable"]), details={"limit": limit})


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        raise ConfigError(f"{name} 必须是正整数。") from None
    if value <= 0:
        raise ConfigError(f"{name} 必须是正整数。")
    return value


@dataclass(frozen=True)
class LimitSettings:
    max_tool_calls: int = 20
    max_tokens: int = 4096
    daily_invocations: int = 200
    model_id: str = DEFAULT_MODEL_ID
    usage_table: str = DEFAULT_USAGE_TABLE

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LimitSettings":
        env = os.environ if env is None else env
        return cls(
            max_tool_calls=_positive_int(env, "MDR_AGENT_MAX_TOOL_CALLS", 20),
            max_tokens=_positive_int(env, "MDR_AGENT_MAX_TOKENS", 4096),
            daily_invocations=_positive_int(env, "MDR_AGENT_DAILY_INVOCATIONS", 200),
            model_id=(env.get("MDR_AGENT_MODEL_ID") or "").strip() or DEFAULT_MODEL_ID,
            usage_table=(env.get("MDR_AGENT_USAGE_TABLE") or "").strip() or DEFAULT_USAGE_TABLE,
        )


class ToolCallCounter:
    """Counts tool calls in one turn; the (max+1)th ``record()`` raises."""

    def __init__(self, max_calls: int):
        if max_calls <= 0:
            raise ValueError("max_calls must be positive")
        self.max = max_calls
        self.count = 0
        self._lock = threading.Lock()

    def record(self) -> None:
        with self._lock:
            if self.count >= self.max:
                raise LimitExceeded("tool_calls")
            self.count += 1


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DailyUsage:
    """Atomic per-actor per-UTC-day invocation counter."""

    TTL = timedelta(days=2)

    def __init__(self, table_resource_factory: Callable[[], Any], table_name: str,
                 clock: Callable[[], datetime] = _utc_now, limit: int = 200):
        if limit <= 0:
            raise ValueError("limit must be positive")
        self._factory = table_resource_factory
        self._table_name = table_name
        self._clock = clock
        self._limit = limit

    def consume(self, actor_id: str) -> None:
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise LimitExceeded("usage_unavailable")
        try:
            now = self._clock().astimezone(timezone.utc)
            key = f"{actor_id}#{now:%Y-%m-%d}"
            table = self._factory().Table(self._table_name)
            table.update_item(
                Key={"pk": key},
                UpdateExpression="ADD #c :one SET expiresAt = :ttl",
                ConditionExpression="attribute_not_exists(#c) OR #c < :limit",
                ExpressionAttributeNames={"#c": "count"},
                ExpressionAttributeValues={":one": 1, ":limit": self._limit,
                                           ":ttl": int((now + self.TTL).timestamp())},
            )
        except Exception as exc:  # noqa: BLE001 - fail closed on any error
            response = getattr(exc, "response", None) or {}
            if (response.get("Error") or {}).get("Code") == "ConditionalCheckFailedException":
                raise LimitExceeded("daily_invocations") from None
            raise LimitExceeded("usage_unavailable") from exc
