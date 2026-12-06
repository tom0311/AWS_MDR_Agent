"""Scripted Strands model for tests: replays turns as Bedrock converse-stream events, no network."""

from __future__ import annotations

import json
from typing import Any

from strands.models.model import Model


class StubModel(Model):
    """Each turn is ``{"text": str}`` or ``{"tool": name, "input": dict, "id": str}``.

    Records the messages and tool specs it was given so tests can inspect them.
    """

    def __init__(self, turns: list[dict]):
        self.turns = list(turns)
        self.calls: list[dict] = []

    def update_config(self, **model_config: Any) -> None:
        return None

    def get_config(self) -> Any:
        return {}

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError
        yield  # pragma: no cover

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.calls.append({"messages": messages, "tool_specs": tool_specs or [], "system_prompt": system_prompt})
        turn = self.turns.pop(0) if self.turns else {"text": ""}
        yield {"messageStart": {"role": "assistant"}}
        if "tool" in turn:
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": turn.get("id", "t1"),
                                                                "name": turn["tool"]}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(turn.get("input", {}))}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": turn["text"]}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}


def answer(summary: str, findings: list | None = None, plan: list | None = None) -> dict:
    """A final turn whose text is the structured agent output (PLAN_SCHEMA)."""
    out: dict = {"summary": summary}
    if findings is not None:
        out["findings"] = findings
    if plan is not None:
        out["plan"] = plan
    return {"text": json.dumps(out, ensure_ascii=False)}
