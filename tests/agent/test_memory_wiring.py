"""Short-term Memory in the Runtime (task 17.6): per actor+session, redacted, history replayed."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import agent.app as app_mod
from agent.limits import LimitSettings
from agent.memory.history import to_messages, turn_events
from agent.memory.session import AgentCoreMemoryStore, InMemoryStore
from mdr_core.context import RequestContext
from tools.identity import Identity

from .stub_model import StubModel, answer
from .test_gateway_tools import URL, FakeGateway

FAKE_KEY = "AKIAIOSFODNN7EXAMPLE"  # AWS documentation example key  # pragma: allowlist secret


def test_to_messages_alternates_and_trims():
    events = [{"role": "ASSISTANT", "text": "orphan"}, {"role": "USER", "text": "q1"}, {"role": "USER", "text": "q1b"},
              {"role": "ASSISTANT", "text": "a1"}, {"role": "TOOL", "text": "x"}, {"role": "USER", "text": ""},
              {"role": "USER", "text": "q2"}, {"role": "ASSISTANT", "text": "a2"}, {"role": "USER", "text": "dangling"}, "bad"]
    msgs = to_messages(events)
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[0]["content"][0]["text"] == "q1\nq1b"
    assert to_messages(events, max_messages=2) == [{"role": "user", "content": [{"text": "q2"}]},
                                                   {"role": "assistant", "content": [{"text": "a2"}]}]
    assert to_messages([], 20) == [] and to_messages(events, 0) == []


def test_turn_events_shape():
    assert turn_events("q", "a") == [{"role": "USER", "text": "q"}, {"role": "ASSISTANT", "text": "a"}]


def _run(store, model, actor="user-1", session="s" * 40, prompt="状态？"):
    run = app_mod._default_runner(LimitSettings(), {"MDR_AGENT_GATEWAY_URL": URL}, store)
    return run(Identity(actor, "MdrViewer"), RequestContext(sessionId=session, actorId=actor), {}, prompt)


def _patch(monkeypatch, models):
    monkeypatch.setattr("agent.gateway.client.urllib_post", FakeGateway())
    it = iter(models)
    monkeypatch.setattr("agent.agent.bedrock_model", lambda settings, **kw: next(it))


def test_second_turn_sees_first_turn_history(monkeypatch):
    store = InMemoryStore()
    m1, m2 = StubModel([answer("答复一")]), StubModel([answer("答复二")])
    _patch(monkeypatch, [m1, m2])
    _run(store, m1, prompt="问题一")
    _run(store, m2, prompt="问题二")
    texts = [(m["role"], m["content"][0]["text"]) for m in m2.calls[0]["messages"]]
    assert texts == [("user", "问题一"), ("assistant", "答复一"), ("user", "问题二")]


def test_history_is_isolated_by_actor_and_session(monkeypatch):
    store = InMemoryStore()
    models = [StubModel([answer("a")]) for _ in range(3)]
    _patch(monkeypatch, models)
    _run(store, models[0], actor="user-1", session="s" * 40, prompt="秘密问题")
    _run(store, models[1], actor="user-2", session="s" * 40)
    _run(store, models[2], actor="user-1", session="t" * 40)
    for m in models[1:]:
        assert len(m.calls[0]["messages"]) == 1  # only the new prompt


def test_memory_writes_are_redacted(monkeypatch):
    store = InMemoryStore()
    model = StubModel([answer(f"密钥是 {FAKE_KEY}")])
    _patch(monkeypatch, [model])
    _run(store, model, prompt=f"我的 key {FAKE_KEY}")
    stored = store.list_events("user-1", "s" * 40)
    assert len(stored) == 2 and FAKE_KEY not in str(stored)


def test_memory_write_failure_does_not_fail_turn(monkeypatch):
    class Broken(InMemoryStore):
        def create_event(self, *a, **k):
            raise RuntimeError("down")

    model = StubModel([answer("ok")])
    _patch(monkeypatch, [model])
    assert _run(Broken(), model) == {"summary": "ok"}


def test_no_memory_configured_is_stateless(monkeypatch):
    model = StubModel([answer("ok")])
    _patch(monkeypatch, [model])
    assert _run(None, model) == {"summary": "ok"} and len(model.calls[0]["messages"]) == 1
    assert app_mod._memory_store({}) is None


def test_agentcore_store_orders_events_by_timestamp():
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def ev(text, dt):
        return {"eventTimestamp": t0 + timedelta(seconds=dt),
                "payload": [{"conversational": {"content": {"text": text}, "role": "USER"}}]}

    client = MagicMock()
    client.list_events.side_effect = [{"events": [ev('{"text": "c"}', 3), ev('{"text": "a"}', 1)], "nextToken": "n"},
                                      {"events": [ev('{"text": "b"}', 2)]}]
    store = AgentCoreMemoryStore(client, "mem-1")
    assert [e["text"] for e in store.list_events("u", "s")] == ["a", "b", "c"]
