"""Short-term conversation history from session Memory events (task 17.6).

Events are ``{"role": "USER"|"ASSISTANT", "text": str}`` written by the Runtime entry after
each turn (already redacted by ``SessionMemory.add``). Only the last ``max_messages`` are
replayed, starting with a user message and alternating roles, as Bedrock Converse requires.
Tool calls and results are not replayed: deployment conclusions must come from this turn's
tool calls (Req 10.3).
"""

from __future__ import annotations

from collections.abc import Iterable

DEFAULT_MAX_MESSAGES = 20
_ROLES = {"USER": "user", "ASSISTANT": "assistant"}


def turn_events(prompt: str, answer: str) -> list[dict]:
    return [{"role": "USER", "text": prompt}, {"role": "ASSISTANT", "text": answer}]


def to_messages(events: Iterable[dict], max_messages: int = DEFAULT_MAX_MESSAGES) -> list[dict]:
    merged: list[dict] = []
    for event in events:
        role = _ROLES.get(str(event.get("role", "")).upper()) if isinstance(event, dict) else None
        text = event.get("text") if role else None
        if not role or not isinstance(text, str) or not text.strip():
            continue
        if merged and merged[-1]["role"] == role:  # keep strict alternation
            merged[-1]["content"][0]["text"] += "\n" + text
        else:
            merged.append({"role": role, "content": [{"text": text}]})
    while merged and merged[-1]["role"] != "assistant":  # the new prompt is appended by the agent
        merged.pop()
    tail = merged[-max_messages:] if max_messages > 0 else []
    while tail and tail[0]["role"] != "user":
        tail = tail[1:]
    return tail
