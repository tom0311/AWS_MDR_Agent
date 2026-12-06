import pytest

from agent.memory.session import AgentCoreMemoryStore, InMemoryStore, SessionMemory

SECRET = "AKIAIOSFODNN7EXAMPLE"


def test_redacts_before_store():
    store = InMemoryStore()
    m = SessionMemory(store, "u1", "s1")
    m.add({"role": "USER", "text": f"key {SECRET}", "secretAccessKey": "abc"})
    stored = store.list_events("u1", "s1")[0]
    assert SECRET not in str(stored) and "abc" not in str(stored)


def test_isolation():
    store = InMemoryStore()
    SessionMemory(store, "u1", "s1").add({"text": "one"})
    assert SessionMemory(store, "u1", "s2").events() == []
    assert SessionMemory(store, "u2", "s1").events() == []
    assert SessionMemory(store, "u1", "s1").events() == [{"text": "one"}]


@pytest.mark.parametrize("a,s", [("", "s"), ("a", ""), ("  ", "s"), (None, "s")])
def test_empty_ids(a, s):
    with pytest.raises(ValueError):
        SessionMemory(InMemoryStore(), a, s)


class FakeClient:
    def __init__(self):
        self.created, self.pages = [], []

    def create_event(self, **kw):
        self.created.append(kw)

    def list_events(self, **kw):
        self.last = kw
        return self.pages.pop(0)


def test_agentcore_adapter():
    c = FakeClient()
    store = AgentCoreMemoryStore(c, "mem-1")
    SessionMemory(store, "u1", "s1").add({"role": "assistant", "text": f"hi {SECRET}"})
    kw = c.created[0]
    assert (kw["memoryId"], kw["actorId"], kw["sessionId"]) == ("mem-1", "u1", "s1")
    item = kw["payload"][0]["conversational"]
    assert item["role"] == "ASSISTANT" and SECRET not in item["content"]["text"]
    assert kw["eventTimestamp"] is not None
    c.pages = [{"events": [{"payload": [{"conversational": {"content": {"text": item["content"]["text"]}, "role": "ASSISTANT"}}]}],
                "nextToken": "t"}, {"events": []}]
    out = store.list_events("u1", "s1")
    assert out[0]["role"] == "assistant" and c.last["nextToken"] == "t" and c.last["memoryId"] == "mem-1"
