"""Structured output with enforced evidence in the Runtime (Req 10.3/10.9, user decision)."""

from __future__ import annotations

import pytest

import agent.app as app_mod
from agent.limits import LimitSettings
from agent.plan.output import PlanRejected, parse_output, retry_prompt, run_validated
from agent.plan.schema import ToolCallRecord
from mdr_core.context import RequestContext
from tools.identity import Identity

from .stub_model import StubModel, answer
from .test_app import HEADERS, SESSION, FixedIdentity, Usage
from .test_gateway_tools import URL, FakeGateway

READ = "mdr-read-tools___get_deployment_status"
CHANGE = "mdr-change-tools___deploy_phase"
FINDING = lambda ev: [{"item": "P1 部署", "status": "ok", "evidence": ev}]  # noqa: E731


@pytest.mark.parametrize("text,expected", [
    ('{"summary": "a"}', {"summary": "a"}),
    ('```json\n{"summary": "a"}\n```', {"summary": "a"}),
    ('前言 {"summary": "a"} 结尾', {"summary": "a"}),
    ("没有 JSON", None), ("[1, 2]", None), ('{"summary": ', None), (None, None),
])
def test_parse_output(text, expected):
    assert parse_output(text) == expected


def test_run_validated_accepts_cited_read_call():
    calls = [ToolCallRecord("c1", READ, "READ", True)]
    out = run_validated(lambda p: '{"summary": "ok", "findings": [{"item": "x", "status": "ok", "evidence": ["c1"]}]}',
                        "q", lambda: calls)
    assert out["findings"][0]["evidence"] == ["c1"]


def test_run_validated_retries_once_with_violation_codes():
    prompts = []
    replies = iter(['不是 JSON', '{"summary": "ok"}'])

    def ask(p):
        prompts.append(p)
        return next(replies)

    assert run_validated(ask, "q", lambda: []) == {"summary": "ok"}
    assert prompts[0] == "q" and "SCHEMA_INVALID" in prompts[1] and prompts[1] == retry_prompt(["SCHEMA_INVALID"])


@pytest.mark.parametrize("calls,evidence,code", [
    ([], ["c1"], "FINDINGS_WITHOUT_READ"),
    ([ToolCallRecord("c1", READ, "READ", True)], [], "EVIDENCE_EMPTY"),
    ([ToolCallRecord("c1", READ, "READ", True)], ["c9"], "EVIDENCE_UNKNOWN_CALL"),
    ([ToolCallRecord("c1", READ, "READ", False)], ["c1"], "EVIDENCE_CALL_FAILED"),
    ([ToolCallRecord("c1", READ, "READ", True), ToolCallRecord("c2", CHANGE, "CHANGE", True)], ["c2"],
     "EVIDENCE_NOT_READ"),
])
def test_run_validated_rejects_after_retry(calls, evidence, code):
    text = '{"summary": "s", "findings": [{"item": "x", "status": "ok", "evidence": %s}]}' % str(evidence).replace("'", '"')
    with pytest.raises(PlanRejected) as exc:
        run_validated(lambda p: text, "q", lambda: calls)
    assert code in exc.value.violations


# ─── through the Runtime runner and HTTP envelope ──────────────────────────

def _invoke(monkeypatch, turns, stage="SHADOW"):
    gw = FakeGateway()
    monkeypatch.setattr("agent.gateway.client.urllib_post", gw)
    model = StubModel(turns)
    monkeypatch.setattr("agent.agent.bedrock_model", lambda settings, **kw: model)
    run = app_mod._default_runner(LimitSettings(), {"MDR_AGENT_GATEWAY_URL": URL, "MDR_AGENT_STAGE": stage})
    deps = app_mod.Deps(identity=FixedIdentity(), usage=Usage(), run_agent=run)
    return app_mod.handle_invocation({"prompt": "P1 部署了吗？"}, HEADERS, SESSION, deps), model


def test_conclusion_citing_this_turns_read_call_is_returned(monkeypatch):
    (status, body), _ = _invoke(monkeypatch, [
        {"tool": READ, "input": {"deploymentId": "deploy-1"}, "id": "c1"},
        answer("P1 已部署。", FINDING(["c1"]))])
    assert status == 200 and body["message"] == "P1 已部署。"
    assert body["result"]["findings"][0]["evidence"] == ["c1"]


def test_unsupported_conclusion_is_retried_then_rejected(monkeypatch):
    (status, body), model = _invoke(monkeypatch, [answer("P1 已部署。", FINDING(["c1"])),
                                                  answer("P1 已部署。", FINDING(["made-up"]))])
    assert status == 500 and body["details"] == {"component": "plan_validation"}
    assert "P1 已部署" not in str(body)
    assert len(model.calls) == 2 and "FINDINGS_WITHOUT_READ" in str(model.calls[1]["messages"][-1])


def test_retry_may_call_tools_to_collect_evidence(monkeypatch):
    (status, body), _ = _invoke(monkeypatch, [
        answer("P1 已部署。", FINDING(["guess"])),
        {"tool": READ, "input": {"deploymentId": "deploy-1"}, "id": "c7"},
        answer("核实后：P1 已部署。", FINDING(["c7"]))])
    assert status == 200 and body["result"]["findings"][0]["evidence"] == ["c7"]


def test_free_text_answer_is_retried_into_json(monkeypatch):
    (status, body), _ = _invoke(monkeypatch, [{"text": "P1 应该部署好了"}, answer("无法确认，需要先查询。")])
    assert status == 200 and body["message"] == "无法确认，需要先查询。" and "findings" not in body["result"]


def test_change_step_in_plan_must_require_approval(monkeypatch):
    bad = [{"step": "部署 P1", "tool": "deploy_phase", "args": {}, "risk": "CHANGE", "requiresApproval": False}]
    good = [dict(bad[0], requiresApproval=True)]
    (status, body), _ = _invoke(monkeypatch, [answer("计划", plan=bad), answer("计划", plan=good)])
    assert status == 200 and body["result"]["plan"][0]["requiresApproval"] is True


def test_runner_returns_structured_output(monkeypatch):
    gw = FakeGateway()
    monkeypatch.setattr("agent.gateway.client.urllib_post", gw)
    monkeypatch.setattr("agent.agent.bedrock_model", lambda settings, **kw: StubModel([answer("ok")]))
    run = app_mod._default_runner(LimitSettings(), {"MDR_AGENT_GATEWAY_URL": URL})
    assert run(Identity("u", "MdrViewer"), RequestContext(sessionId="s"), {}, "hi") == {"summary": "ok"}
