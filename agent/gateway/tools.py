"""Gateway MCP tools as Strands tools for one invocation (task 17.2, design §12).

* Tools come only from the Gateway ``tools/list`` of the calling user (the Gateway already
  filters by Policy: role and release stage, spike S4) and are filtered again by
  ``tool_catalog.visible_tools`` for the agent stage (defence in depth, Property 22).
* Every call goes through ``GatewayClient.call_tool`` with the caller's ``Authorization`` and
  ``X-Mdr-Session-Id``; the agent never calls AWS or tool Lambdas directly.
* ``ToolCallLimit`` is a hook that cancels the (max+1)th call and stops the turn (D2).
* Each completed call is recorded as a ``ToolCallRecord`` for ``validate_plan`` evidence.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from strands.hooks import BeforeToolCallEvent, HookProvider, HookRegistry
from strands.tools.tools import PythonAgentTool

from mdr_core.context import RequestContext

from ..limits import LimitExceeded, ToolCallCounter
from ..plan.schema import ToolCallRecord
from ..telemetry.tracing import record, span_attributes, tool_context, tracer
from .client import GatewayClient, GatewayError
from .tool_catalog import tool_risk, visible_tools

_GATEWAY_FAILED = "工具调用失败，请稍后重试。"


@dataclass
class TurnState:
    """What happened in one turn: tool call records and whether the call cap was hit."""

    calls: list[ToolCallRecord] = field(default_factory=list)
    limit_hit: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, call: ToolCallRecord) -> None:
        with self._lock:
            self.calls.append(call)


class ToolCallLimit(HookProvider):
    """Cancels tool calls beyond ``max_calls`` in this turn and stops the agent loop."""

    def __init__(self, max_calls: int, state: TurnState) -> None:
        self._counter = ToolCallCounter(max_calls)
        self._state = state

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self._before)

    def _before(self, event: BeforeToolCallEvent) -> None:
        try:
            self._counter.record()
        except LimitExceeded as exc:
            self._state.limit_hit = True
            event.cancel_tool = exc.message
            event.agent.cancel(after_current_tools=True)


def _result(tool_use: dict, status: str, payload: Any) -> dict:
    """Tool result for the model; ``callId`` is what ``findings[].evidence`` must cite."""
    body = {"callId": tool_use["toolUseId"], "result": payload}
    return {"toolUseId": tool_use["toolUseId"], "status": status, "content": [{"json": body}]}


def _content_of(result: Any) -> tuple[bool, Any]:
    """(ok, payload) from an MCP ``tools/call`` result."""
    if not isinstance(result, dict):
        return False, _GATEWAY_FAILED
    ok = not result.get("isError")
    if "structuredContent" in result:
        return ok, result["structuredContent"]
    texts = [c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
    text = "\n".join(texts)
    try:
        return ok, json.loads(text)
    except ValueError:
        return ok, text


def _make_tool(client: GatewayClient, mcp_tool: dict, inbound: Mapping[str, str], state: TurnState,
               ctx: RequestContext) -> PythonAgentTool:
    name = mcp_tool["name"]
    risk = tool_risk(name)
    spec = {"name": name, "description": mcp_tool.get("description") or name,
            "inputSchema": {"json": mcp_tool.get("inputSchema") or {"type": "object"}}}

    def run(tool_use: dict, **_: Any) -> dict:
        call_id = tool_use["toolUseId"]
        args = tool_use.get("input") if isinstance(tool_use.get("input"), dict) else {}
        with tracer().start_as_current_span("mdr.tool_call") as span:
            try:
                ok, payload = _content_of(client.call_tool(name, args, inbound))
            except GatewayError:
                ok, payload = False, _GATEWAY_FAILED  # Policy denials arrive here too
            record(span, span_attributes(tool_context(ctx, args, payload),
                                         {"mdr.toolName": name, "mdr.risk": risk or "", "mdr.ok": ok}))
        state.record(ToolCallRecord(call_id=call_id, tool_name=name, risk=risk or "", ok=ok))
        return _result(tool_use, "success" if ok else "error", payload)

    return PythonAgentTool(name, spec, run)


def gateway_tools(client: GatewayClient, inbound: Mapping[str, str], stage: str, state: TurnState,
                  ctx: RequestContext | None = None) -> list[PythonAgentTool]:
    """Strands tools for this caller and stage. Gateway failures propagate (no tools, no turn)."""
    client.initialize(inbound)
    listed: Iterable[dict] = [t for t in client.list_tools(inbound) if isinstance(t, dict) and isinstance(t.get("name"), str)]
    ctx = ctx or RequestContext()
    return [_make_tool(client, t, inbound, state, ctx) for t in visible_tools(stage, listed)]
