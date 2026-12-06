"""Plan output schema and the deterministic evidence validator (Requirements 10.3, 10.5, 10.9).

``validate_plan`` runs on every Agent output that contains ``findings``. It does not
look at the user's intent. A finding is accepted only when it cites at least one
successful READ tool call made in the same turn.

Violation codes (returned in this order, without duplicates):
``SCHEMA_INVALID``, ``FINDINGS_WITHOUT_READ``, ``EVIDENCE_EMPTY``, ``EVIDENCE_UNKNOWN_CALL``,
``EVIDENCE_NOT_READ``, ``EVIDENCE_CALL_FAILED``, ``PLAN_UNKNOWN_TOOL``, ``PLAN_RISK_MISMATCH``,
``APPROVAL_NOT_REQUIRED``.

An empty ``findings`` list carries no conclusions and is accepted even without READ calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mdr_core.contract.validation import check_schema, first_error
from tools.catalog import CATALOG

PLAN_SCHEMA: dict = {
    "type": "object",
    "required": ["summary"],
    "additionalProperties": False,
    "properties": {
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["item", "status", "evidence"],
                "additionalProperties": False,
                "properties": {
                    "item": {"type": "string"},
                    "status": {"type": "string", "enum": ["ok", "gap", "unknown"]},
                    "evidence": {"type": "array", "items": {"type": "string", "minLength": 1}},
                },
            },
        },
        "plan": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["step", "tool", "args", "risk", "requiresApproval"],
                "additionalProperties": False,
                "properties": {
                    "step": {"type": "string"},
                    "tool": {"type": "string"},
                    "args": {"type": "object"},
                    "risk": {"type": "string", "enum": ["READ", "CHANGE", "DESTRUCTIVE"]},
                    "requiresApproval": {"type": "boolean"},
                },
            },
        },
    },
}
check_schema(PLAN_SCHEMA)


@dataclass(frozen=True)
class ToolCallRecord:
    call_id: str
    tool_name: str
    risk: str
    ok: bool


def validate_plan(output: dict, calls: list[ToolCallRecord]) -> list[str]:
    """Return violation codes; an empty list means the output is valid."""
    if first_error(output, PLAN_SCHEMA) is not None:
        return ["SCHEMA_INVALID"]

    violations: list[str] = []

    def add(code: str) -> None:
        if code not in violations:
            violations.append(code)

    by_id: dict[str, list[ToolCallRecord]] = {}
    for c in calls:
        by_id.setdefault(c.call_id, []).append(c)

    findings: list[dict[str, Any]] = output.get("findings") or []
    if findings and not any(c.risk == "READ" for c in calls):
        add("FINDINGS_WITHOUT_READ")
    for f in findings:
        if not f["evidence"]:
            add("EVIDENCE_EMPTY")
        for ref in f["evidence"]:
            records = by_id.get(ref)
            if not records:
                add("EVIDENCE_UNKNOWN_CALL")
                continue
            if any(r.risk != "READ" for r in records):
                add("EVIDENCE_NOT_READ")
            if any(not r.ok for r in records):
                add("EVIDENCE_CALL_FAILED")

    for step in output.get("plan") or []:
        spec = CATALOG.get(step["tool"])
        if spec is None:
            add("PLAN_UNKNOWN_TOOL")
            continue
        if step["risk"] != spec.risk:
            add("PLAN_RISK_MISMATCH")
        if spec.risk in ("CHANGE", "DESTRUCTIVE") and step["requiresApproval"] is not True:
            add("APPROVAL_NOT_REQUIRED")
    return violations
