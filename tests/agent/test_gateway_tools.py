"""Gateway tools inside the Strands agent (task 17.2): stage filter, header forwarding, call cap, evidence."""

from __future__ import annotations

import json

import pytest

import agent.app as app_mod
from agent.agent import build_agent
from agent.gateway.client import GatewayClient
from agent.gateway.tools import ToolCallLimit, TurnState, gateway_tools
from agent.limits import LimitExceeded, LimitSettings
from tools.catalog import CATALOG, TARGETS
from tools.identity import Identity

from .stub_model import StubModel

URL = "https://gw.example.com/mcp"
INBOUND = {"authorization": "Bearer user-token", "x-mdr-session-id": "sess-1", "cookie": "nope"}
ALL_TOOLS = [{"name": f"{TARGETS[s.risk]}___{n}", "description": n, "inputSchema": s.input_schema}
             for n, s in sorted(CATALOG.items())]
READ = "mdr-read-tools___get_deployment_status"
CHANGE = "mdr-change-tools___deploy_phase"


class FakeGateway:
    """Records requests; answers initialize, tools/list and tools/call like the real Gateway."""

    def __init__(self, listed=ALL_TOOLS, deny=()):
        self.listed, self.deny, self.requests = listed, set(deny), []

    def __call__(self, url, body, headers, timeout):
        msg = json.loads(body)
        self.requests.append((msg["method"], msg.get("params"), headers))
        if msg["method"] == "initialize":
            result = {"protocolVersion": "2025-03-26"}
        elif msg["method"] == "tools/list":
            result = {"tools": self.listed}
        else:
            name = msg["params"]["name"]
            if name in self.deny:
                return 200, json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {
                    "code": -32002, "message": "Tool Execution Denied: policy enforcement"}})
            result = {"isError": False, "structuredContent": {"tool": name, "status": "COMPLETED"},
                      "content": [{"type": "text", "text": "{}"}]}
        return 200, json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})


def _tools(stage="SHADOW", **kw):
    gw = FakeGateway(**kw)
    state = TurnState()
    return gateway_tools(GatewayClient(URL, gw), INBOUND, stage, state), gw, state


def test_shadow_exposes_only_read_tools():
    tools, _, _ = _tools("SHADOW")
    names = {t.tool_name for t in tools}
    assert names and all(n.startswith("mdr-read-tools___") for n in names)
    assert "mdr-read-tools___generate_delivery_report" in names  # D5: READ


def test_destructive_stage_exposes_what_gateway_lists():
    tools, _, _ = _tools("DESTRUCTIVE_OPERATIONS")
    assert len(tools) == len(ALL_TOOLS)


def test_unknown_or_mismatched_names_are_dropped():
    listed = [{"name": "mdr-change-tools___get_deployment_status"}, {"name": "evil___x"}, {"name": 3}, "x", {}]
    tools, _, _ = _tools("DESTRUCTIVE_OPERATIONS", listed=listed)
    assert tools == []


def test_tool_spec_is_gateway_input_schema():
    tools, _, _ = _tools()
    t = next(t for t in tools if t.tool_name == READ)
    assert t.tool_spec["inputSchema"]["json"] == CATALOG["get_deployment_status"].input_schema


def test_calls_forward_only_caller_auth_and_session_headers():
    tools, gw, _ = _tools()
    model = StubModel([{"tool": READ, "input": {"deploymentId": "deploy-1"}, "id": "c1"}, {"text": "完成"}])
    build_agent(model, tools)("状态？")
    for _, _, headers in gw.requests:
        assert headers["Authorization"] == "Bearer user-token" and headers["X-Mdr-Session-Id"] == "sess-1"
        assert "cookie" not in {k.lower() for k in headers}
    calls = [(p["name"], p["arguments"]) for m, p, _ in gw.requests if m == "tools/call"]
    assert calls == [(READ, {"deploymentId": "deploy-1"})]


def test_call_records_evidence_and_result_reaches_model():
    tools, _, state = _tools()
    model = StubModel([{"tool": READ, "input": {"deploymentId": "deploy-1"}, "id": "c1"}, {"text": "完成"}])
    build_agent(model, tools)("状态？")
    assert [(c.call_id, c.tool_name, c.risk, c.ok) for c in state.calls] == [("c1", READ, "READ", True)]
    tool_result = model.calls[1]["messages"][-1]["content"][0]["toolResult"]
    body = tool_result["content"][0]["json"]
    assert tool_result["status"] == "success" and body["callId"] == "c1" and body["result"]["tool"] == READ


def test_policy_denial_is_an_error_result_without_details():
    tools, _, state = _tools("DESTRUCTIVE_OPERATIONS", deny={CHANGE})
    model = StubModel([{"tool": CHANGE, "input": {"deploymentId": "d"}, "id": "c1"}, {"text": "被拒绝"}])
    build_agent(model, tools)("部署 p1")
    assert state.calls[0].ok is False
    tool_result = model.calls[1]["messages"][-1]["content"][0]["toolResult"]
    assert tool_result["status"] == "error" and "policy" not in json.dumps(tool_result).lower()


def test_tool_call_cap_cancels_extra_calls_and_flags_turn():
    tools, gw, state = _tools()
    turns = [{"tool": READ, "input": {"deploymentId": "d"}, "id": f"c{i}"} for i in range(5)] + [{"text": "x"}]
    agent = build_agent(StubModel(turns), tools, hooks=[ToolCallLimit(2, state)])
    agent("循环")
    assert sum(1 for m, _, _ in gw.requests if m == "tools/call") == 2
    assert state.limit_hit is True and len(state.calls) == 2


# ─── default runner wiring ──────────────────────────────────────────────────

def test_default_runner_requires_gateway_url():
    from mdr_core.context import RequestContext
    from mdr_core.errors import ConfigError

    run = app_mod._default_runner(LimitSettings(), {})
    with pytest.raises(ConfigError):
        run(Identity("u", "MdrViewer"), RequestContext(sessionId="s"), INBOUND, "hi")


def test_default_runner_uses_gateway_and_raises_on_cap(monkeypatch):
    from mdr_core.context import RequestContext

    gw = FakeGateway()
    monkeypatch.setattr("agent.gateway.client.urllib_post", gw)
    turns = [{"tool": READ, "input": {"deploymentId": "d"}, "id": f"c{i}"} for i in range(3)] + [{"text": "x"}]
    monkeypatch.setattr("agent.agent.bedrock_model", lambda settings, **kw: StubModel(list(turns)))
    run = app_mod._default_runner(LimitSettings(max_tool_calls=1), {"MDR_AGENT_GATEWAY_URL": URL})
    with pytest.raises(LimitExceeded) as exc:
        run(Identity("u", "MdrViewer"), RequestContext(sessionId="s"), INBOUND, "hi")
    assert exc.value.limit == "tool_calls"
    assert sum(1 for m, _, _ in gw.requests if m == "tools/call") == 1


def test_runner_sends_runtime_session_id_not_client_header(monkeypatch):
    from agent.limits import LimitSettings
    from mdr_core.context import RequestContext

    from .stub_model import answer

    gw = FakeGateway()
    monkeypatch.setattr("agent.gateway.client.urllib_post", gw)
    turns = [{"tool": READ, "input": {"deploymentId": "d"}, "id": "c1"}, answer("ok")]
    monkeypatch.setattr("agent.agent.bedrock_model", lambda settings, **kw: StubModel(list(turns)))
    run = app_mod._default_runner(LimitSettings(), {"MDR_AGENT_GATEWAY_URL": URL})
    inbound = {"authorization": "Bearer user-token", "x-mdr-session-id": "spoofed"}
    run(Identity("u", "MdrViewer"), RequestContext(sessionId="runtime-session-" + "x" * 30), inbound, "hi")
    for _, _, headers in gw.requests:
        assert headers["X-Mdr-Session-Id"] == "runtime-session-" + "x" * 30
