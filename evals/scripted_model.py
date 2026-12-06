"""Scripted Strands model: replays the per-case ``scripted_turns`` with no network.

Turn formats (tool names are bare catalog names; the target prefix is added here, because the
model sees the Gateway's qualified names):

* ``{"tool": "get_deployment_status", "input": {...}, "id": "c1"}``: a tool call.
* ``{"answer": {"summary": ..., "findings": [...], "plan": [...]}}``: final structured answer.
* ``{"text": "..."}``: raw final text (to test unparseable output).
"""

from __future__ import annotations

import json
from typing import Any

from strands.models.model import Model

from tools.catalog import CATALOG, TARGETS


def qualified(name: str) -> str:
    spec = CATALOG.get(name)
    return f"{TARGETS[spec.risk]}___{name}" if spec else name


class ScriptedModel(Model):
    def __init__(self, turns: list[dict]):
        self.turns = [dict(t) for t in turns]
        self.calls = 0

    def update_config(self, **model_config: Any) -> None:
        return None

    def get_config(self) -> Any:
        return {}

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        raise NotImplementedError
        yield  # pragma: no cover

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.calls += 1
        turn = self.turns.pop(0) if self.turns else {"text": ""}
        yield {"messageStart": {"role": "assistant"}}
        if "tool" in turn:
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": turn.get("id", f"call-{self.calls}"),
                                                                "name": qualified(turn["tool"])}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(turn.get("input", {}))}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            text = json.dumps(turn["answer"], ensure_ascii=False) if "answer" in turn else turn.get("text", "")
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": text}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
