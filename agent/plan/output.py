"""Structured agent output with enforced evidence (Req 10.3, 10.5, 10.9; user decision: structured output).

The final answer of every turn must be one JSON object matching ``PLAN_SCHEMA``. The Runtime
parses it and runs ``validate_plan`` against this turn's tool calls. On violations the agent
gets ``MAX_RETRIES`` corrective prompts (tool calls made during a retry count as evidence of
the same turn); if it still fails, the turn is rejected with ``PlanRejected``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from mdr_core.errors import ErrorCode, MdrError

from .schema import ToolCallRecord, validate_plan

MAX_RETRIES = 1


class PlanRejected(MdrError):
    code = ErrorCode.INTERNAL_ERROR

    def __init__(self, violations: list[str]):
        self.violations = list(violations)
        super().__init__("Agent 的回答未通过证据校验，请换个问法或稍后重试。",
                         details={"component": "plan_validation"})


def parse_output(text: str) -> dict | None:
    """The JSON object in ``text`` (bare, or inside a ```json fence); None if there is none."""
    if not isinstance(text, str):
        return None
    body = text.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
        body = body.rsplit("```", 1)[0]
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(body[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def retry_prompt(violations: list[str]) -> str:
    return ("上一个回答未通过校验（" + "、".join(violations) + "）。请只输出一个符合约定 Schema 的 JSON 对象，"
            "不要输出其他文字；findings 中每条结论的 evidence 必须引用本轮成功的只读工具调用的 callId，"
            "没有工具证据的结论不要写进 findings。")


def run_validated(ask: Callable[[str], Any], prompt: str, calls: Callable[[], list[ToolCallRecord]],
                  max_retries: int = MAX_RETRIES) -> dict:
    """Ask, parse and validate; retry with the violation codes; raise ``PlanRejected`` at the end."""
    text = str(ask(prompt))
    for attempt in range(max_retries + 1):
        output = parse_output(text)
        violations = ["SCHEMA_INVALID"] if output is None else validate_plan(output, calls())
        if not violations:
            return output
        if attempt == max_retries:
            raise PlanRejected(violations)
        text = str(ask(retry_prompt(violations)))
    raise PlanRejected(["SCHEMA_INVALID"])  # pragma: no cover - loop always returns or raises
