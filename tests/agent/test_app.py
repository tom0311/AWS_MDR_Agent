"""Runtime entry contract (task 17.1): /ping, /invocations, identity first, fail closed."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

import agent.app as app_mod
from agent.agent import build_agent, system_prompt
from agent.app import Deps, handle_invocation
from agent.limits import LimitExceeded
from mdr_core.errors import UnauthenticatedError
from tools.identity import Identity, UnverifiedIdentityResolver

from .stub_model import StubModel, answer

SESSION = "s" * 40
HEADERS = {"Authorization": "Bearer t"}


class FixedIdentity:
    def __init__(self, identity=Identity("user-1", "MdrViewer")):
        self.identity = identity
        self.seen: list[dict] = []

    def resolve(self, headers):
        self.seen.append(headers)
        if headers.get("authorization") != "Bearer t":
            raise UnauthenticatedError()
        return self.identity


class Usage:
    def __init__(self, fail: str | None = None):
        self.actors: list[str] = []
        self.fail = fail

    def consume(self, actor_id):
        self.actors.append(actor_id)
        if self.fail:
            raise LimitExceeded(self.fail)


def _deps(identity=None, usage=None, reply="ok"):
    runs = []

    def run(identity, ctx, headers, prompt):
        runs.append((identity, ctx, prompt))
        return {"summary": reply}

    return Deps(identity=identity or FixedIdentity(), usage=usage or Usage(), run_agent=run), runs


def test_success_binds_actor_from_verified_identity():
    deps, runs = _deps()
    status, body = handle_invocation({"prompt": " 部署状态如何 "}, HEADERS, SESSION, deps)
    assert status == 200 and body["message"] == "ok" and body["sessionId"] == SESSION
    assert body["result"] == {"summary": "ok"}
    (identity, ctx, prompt), = runs
    assert ctx.actorId == "user-1" and ctx.sessionId == SESSION and prompt == "部署状态如何"
    assert deps.usage.actors == ["user-1"]


def test_actor_id_in_payload_is_ignored():
    deps, runs = _deps()
    handle_invocation({"prompt": "x", "actorId": "someone-else"}, HEADERS, SESSION, deps)
    assert runs[0][1].actorId == "user-1"


@pytest.mark.parametrize("headers", [None, {}, {"Authorization": "Bearer wrong"}])
def test_unauthenticated_is_401_and_nothing_runs(headers):
    deps, runs = _deps()
    status, body = handle_invocation({"prompt": "x"}, headers, SESSION, deps)
    assert status == 401 and body["code"] == "UNAUTHENTICATED"
    assert runs == [] and deps.usage.actors == []


def test_unconfigured_identity_fails_closed():
    deps, runs = _deps(identity=UnverifiedIdentityResolver())
    status, _ = handle_invocation({"prompt": "x"}, HEADERS, SESSION, deps)
    assert status == 401 and runs == []


@pytest.mark.parametrize("session", [None, "", "   "])
def test_missing_session_is_400(session):
    deps, runs = _deps()
    status, body = handle_invocation({"prompt": "x"}, HEADERS, session, deps)
    assert status == 400 and body["details"] == {"field": "sessionId"} and runs == []


@pytest.mark.parametrize("payload", [None, [], "x", {}, {"prompt": ""}, {"prompt": 3}, {"prompt": "a" * 4001}])
def test_bad_prompt_is_400_and_not_counted(payload):
    deps, runs = _deps()
    status, body = handle_invocation(payload, HEADERS, SESSION, deps)
    assert status == 400 and body["details"] == {"field": "prompt"}
    assert runs == [] and deps.usage.actors == []


@pytest.mark.parametrize("limit", ["daily_invocations", "usage_unavailable"])
def test_usage_limit_is_429_before_agent_runs(limit):
    deps, runs = _deps(usage=Usage(fail=limit))
    status, body = handle_invocation({"prompt": "x"}, HEADERS, SESSION, deps)
    assert status == 429 and body["code"] == "LIMIT_EXCEEDED" and body["details"] == {"limit": limit}
    assert runs == []


def test_agent_failure_is_500_without_internal_text():
    def boom(*a):
        raise RuntimeError("secret internals AKIA0000000000000000")  # pragma: allowlist secret (fake)

    deps = Deps(identity=FixedIdentity(), usage=Usage(), run_agent=boom)
    status, body = handle_invocation({"prompt": "x"}, HEADERS, SESSION, deps)
    assert status == 500 and body["code"] == "INTERNAL_ERROR" and "secret" not in str(body)


def test_deps_from_env_fail_closed_by_default():
    deps = app_mod.deps_from_env({})
    assert isinstance(deps.identity, UnverifiedIdentityResolver)
    with pytest.raises(LimitExceeded):
        deps.usage.consume("user-1")


# ─── HTTP contract through BedrockAgentCoreApp ──────────────────────────────

@pytest.fixture
def client(monkeypatch):
    deps, runs = _deps(reply="来自 stub")
    monkeypatch.setattr(app_mod, "_deps", deps)
    return TestClient(app_mod.app), runs


def test_ping(client):
    c, _ = client
    r = c.get("/ping")
    assert r.status_code == 200 and r.json()["status"] in ("Healthy", "HealthyBusy")


def test_invocations_http_contract(client):
    c, runs = client
    r = c.post("/invocations", json={"prompt": "hi"},
               headers={**HEADERS, "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": SESSION})
    assert r.status_code == 200 and r.json()["message"] == "来自 stub"
    assert runs[0][1].sessionId == SESSION


def test_invocations_http_without_token_is_401(client):
    c, runs = client
    r = c.post("/invocations", json={"prompt": "hi"},
               headers={"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": SESSION})
    assert r.status_code == 401 and runs == []


# ─── Strands agent with the stub model (no Bedrock) ─────────────────────────

def test_build_agent_runs_with_stub_model():
    model = StubModel([{"text": "当前没有调用工具，无法给出部署结论。"}])
    agent = build_agent(model)
    result = agent("部署状态如何？")
    assert "无法给出部署结论" in str(result)
    assert model.calls[0]["system_prompt"] == system_prompt()


def test_build_agent_executes_a_tool_call_with_stub_model():
    from strands import tool

    seen = []

    @tool
    def get_deployment_status(deploymentId: str) -> dict:
        """Return deployment status."""
        seen.append(deploymentId)
        return {"status": "COMPLETED"}

    model = StubModel([{"tool": "get_deployment_status", "input": {"deploymentId": "deploy-1"}},
                       {"text": "部署已完成。"}])
    result = build_agent(model, tools=[get_deployment_status])("状态？")
    assert seen == ["deploy-1"] and "部署已完成" in str(result)
    assert [s["name"] for s in model.calls[0]["tool_specs"]] == ["get_deployment_status"]


def test_bedrock_model_uses_configured_model_and_max_tokens(monkeypatch):
    from agent.agent import bedrock_model
    from agent.limits import LimitSettings

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")  # pragma: allowlist secret (fake)
    model = bedrock_model(LimitSettings(max_tokens=123, model_id="us.anthropic.claude-sonnet-4-6"), region="us-east-1")
    cfg = model.get_config()
    assert cfg["model_id"] == "us.anthropic.claude-sonnet-4-6" and cfg["max_tokens"] == 123


def test_bedrock_model_guardrail_config(monkeypatch):
    from agent.agent import bedrock_model
    from agent.limits import LimitSettings

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")  # pragma: allowlist secret (fake)
    cfg = bedrock_model(LimitSettings(), region="us-east-1", guardrail=("gr-1", "3")).get_config()
    assert (cfg["guardrail_id"], cfg["guardrail_version"]) == ("gr-1", "3")
    assert cfg["guardrail_latest_message"] is True and cfg["guardrail_redact_output"] is True
    assert "guardrail_id" not in bedrock_model(LimitSettings(), region="us-east-1").get_config()


def test_runner_passes_guardrail_from_env(monkeypatch):
    from mdr_core.context import RequestContext

    from .test_gateway_tools import URL, FakeGateway

    seen = {}

    def fake_model(settings, **kw):
        seen.update(kw)
        return StubModel([answer("ok")])

    monkeypatch.setattr("agent.gateway.client.urllib_post", FakeGateway())
    monkeypatch.setattr("agent.agent.bedrock_model", fake_model)
    from agent.limits import LimitSettings

    run = app_mod._default_runner(LimitSettings(), {"MDR_AGENT_GATEWAY_URL": URL, "MDR_AGENT_GUARDRAIL_ID": "gr-1",
                                                    "MDR_AGENT_GUARDRAIL_VERSION": "2"})
    run(Identity("u", "MdrViewer"), RequestContext(sessionId="s"), {}, "hi")
    assert seen["guardrail"] == ("gr-1", "2")
