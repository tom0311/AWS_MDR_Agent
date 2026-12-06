"""Short-term session memory scoped to ``actorId + sessionId`` (Req 10.6, 13.1)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Protocol

from mdr_core.redaction import redact


class MemoryStore(Protocol):
    def create_event(self, actor_id: str, session_id: str, payload: dict) -> None: ...
    def list_events(self, actor_id: str, session_id: str) -> list[dict]: ...


class SessionMemory:
    """Bound to one actor/session; offers no way to address any other."""

    def __init__(self, store: MemoryStore, actor_id: str, session_id: str) -> None:
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise ValueError("actor_id is required")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id is required")
        self._store = store
        self._actor_id = actor_id
        self._session_id = session_id

    def add(self, payload: dict) -> None:
        self._store.create_event(self._actor_id, self._session_id, redact(payload))

    def events(self) -> list[dict]:
        return list(self._store.list_events(self._actor_id, self._session_id))


class InMemoryStore:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], list[dict]] = {}

    def create_event(self, actor_id: str, session_id: str, payload: dict) -> None:
        self._data.setdefault((actor_id, session_id), []).append(json.loads(json.dumps(payload)))

    def list_events(self, actor_id: str, session_id: str) -> list[dict]:
        return [json.loads(json.dumps(e)) for e in self._data.get((actor_id, session_id), [])]


_ROLES = {"USER", "ASSISTANT", "TOOL", "OTHER"}


class AgentCoreMemoryStore:
    """Adapter over boto3 ``bedrock-agentcore`` ``create_event`` / ``list_events``.

    One payload maps to one conversational item; ``role`` is taken from payload["role"]
    (USER|ASSISTANT|TOOL, default OTHER).
    The whole (already redacted) payload is stored as JSON text, so ``list_events``
    round-trips the dict.
    """

    def __init__(self, client: Any, memory_id: str, clock: Any = None) -> None:
        if not memory_id:
            raise ValueError("memory_id is required")
        self._client = client
        self._memory_id = memory_id
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def create_event(self, actor_id: str, session_id: str, payload: dict) -> None:
        role = str(payload.get("role", "OTHER")).upper()
        role = role if role in _ROLES else "OTHER"
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        self._client.create_event(
            memoryId=self._memory_id, actorId=actor_id, sessionId=session_id,
            eventTimestamp=self._clock(),
            payload=[{"conversational": {"content": {"text": text}, "role": role}}])

    def list_events(self, actor_id: str, session_id: str) -> list[dict]:
        """Payloads in chronological order (sorted by ``eventTimestamp``; API order is not relied on)."""
        timed: list[tuple[Any, int, dict]] = []
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"memoryId": self._memory_id, "actorId": actor_id,
                                      "sessionId": session_id, "includePayloads": True}
            if token:
                kwargs["nextToken"] = token
            resp = self._client.list_events(**kwargs)
            for event in resp.get("events", []):
                ts = _timestamp(event.get("eventTimestamp"))
                for item in event.get("payload", []):
                    text = item.get("conversational", {}).get("content", {}).get("text")
                    if text is None:
                        continue
                    try:
                        value = json.loads(text)
                    except ValueError:
                        value = {"text": text}
                    timed.append((ts, len(timed), value if isinstance(value, dict) else {"text": text}))
            token = resp.get("nextToken")
            if not token:
                return [v for _, _, v in sorted(timed, key=lambda x: (x[0], x[1]))]


def _timestamp(value: Any) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return 0.0
