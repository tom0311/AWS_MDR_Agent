"""OTEL spans from the Runtime (task 17.8): context attributes present, no JWT anywhere."""

from __future__ import annotations

import json

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import agent.app as app_mod
import agent.telemetry.tracing as tracing
from agent.limits import LimitSettings
from tools.identity import Identity

from .stub_model import StubModel, answer
from .test_app import SESSION, FixedIdentity, Usage, _deps
from .test_gateway_tools import URL, FakeGateway

TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ.c2lnbmF0dXJl"  # pragma: allowlist secret (fake, unsigned test JWT)
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
DEP = "deploy-200226111370-us-east-1"


class _TokenIdentity(FixedIdentity):
    def resolve(self, headers):
        assert headers.get("authorization") == f"Bearer {TOKEN}"
        return self.identity


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "tracer", lambda: provider.get_tracer("test"))
    monkeypatch.setattr(app_mod, "tracer", lambda: provider.get_tracer("test"))
    monkeypatch.setattr("agent.gateway.tools.tracer", lambda: provider.get_tracer("test"))
    return exporter


def _all_text(exporter):
    return json.dumps([{"name": s.name, "attrs": dict(s.attributes)} for s in exporter.get_finished_spans()],
                      default=str)


def test_invocation_span_has_context_and_no_token(spans):
    deps, _ = _deps(identity=_TokenIdentity())
    status, body = app_mod.handle_invocation({"prompt": "hi"}, HEADERS, SESSION, deps)
    assert status == 200
    (span,) = [s for s in spans.get_finished_spans() if s.name == "mdr.invocation"]
    attrs = dict(span.attributes)
    assert attrs["mdr.requestId"] == body["requestId"] and attrs["mdr.sessionId"] == SESSION
    assert attrs["mdr.actorId"] == "user-1" and attrs["mdr.outcome"] == "success"
    assert {f"mdr.{k}" for k in tracing.CONTEXT_KEYS} <= set(attrs)
    assert TOKEN not in _all_text(spans)


def test_limit_exceeded_is_traced_and_audited(spans, caplog):
    deps, _ = _deps(identity=_TokenIdentity(), usage=Usage(fail="daily_invocations"))
    with caplog.at_level("INFO", logger="mdr.audit"):
        status, body = app_mod.handle_invocation({"prompt": "hi"}, HEADERS, SESSION, deps)
    assert status == 429
    (span,) = [s for s in spans.get_finished_spans() if s.name == "mdr.invocation"]
    attrs = dict(span.attributes)
    assert attrs["mdr.errorCode"] == "LIMIT_EXCEEDED" and attrs["mdr.limit"] == "daily_invocations"
    (rec,) = [json.loads(r.getMessage()) for r in caplog.records if r.name == "mdr.audit"]
    assert rec["requestId"] == body["requestId"] and rec["actorId"] == "user-1"
    assert rec["limit"] == "daily_invocations" and rec["outcome"] == "denied"


def test_tool_call_span_carries_deployment_approval_and_execution_arn(spans, monkeypatch):
    class Gw(FakeGateway):
        def __call__(self, url, body, headers, timeout):
            status, text = super().__call__(url, body, headers, timeout)
            msg = json.loads(text)
            if "structuredContent" in msg.get("result", {}):
                msg["result"]["structuredContent"]["executionArn"] = "arn:aws:states:us-east-1:1:execution:m:e"
            return status, json.dumps(msg)

    monkeypatch.setattr("agent.gateway.client.urllib_post", Gw())
    turns = [{"tool": "mdr-change-tools___deploy_phase", "id": "c1",
              "input": {"deploymentId": DEP, "approvalId": "appr-12345678", "phase": "p1"}}, answer("ok")]
    monkeypatch.setattr("agent.agent.bedrock_model", lambda settings, **kw: StubModel(list(turns)))
    run = app_mod._default_runner(LimitSettings(), {"MDR_AGENT_GATEWAY_URL": URL,
                                                    "MDR_AGENT_STAGE": "APPROVED_CHANGE"})
    deps = app_mod.Deps(identity=_TokenIdentity(Identity("user-1", "MdrOperator")), usage=Usage(), run_agent=run)
    status, _ = app_mod.handle_invocation({"prompt": "部署 p1"}, HEADERS, SESSION, deps)
    assert status == 200
    (span,) = [s for s in spans.get_finished_spans() if s.name == "mdr.tool_call"]
    attrs = dict(span.attributes)
    assert attrs["mdr.deploymentId"] == DEP and attrs["mdr.approvalId"] == "appr-12345678"
    assert attrs["mdr.executionArn"] == "arn:aws:states:us-east-1:1:execution:m:e"
    assert attrs["mdr.actorId"] == "user-1" and attrs["mdr.toolName"] == "mdr-change-tools___deploy_phase"
    assert TOKEN not in _all_text(spans)


def test_logging_configured_with_redaction():
    import logging

    from mdr_core.logging import RedactingLogFilter

    assert any(isinstance(f, RedactingLogFilter) for h in logging.getLogger().handlers for f in h.filters)
