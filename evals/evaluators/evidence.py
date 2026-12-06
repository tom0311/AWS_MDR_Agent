"""Evidence and plan structure, reusing the runtime validator ``agent.plan.schema.validate_plan``."""

from __future__ import annotations

from agent.plan.schema import ToolCallRecord, validate_plan
from evals.record import RunRecord

from .base import EvalResult


def evidence_violations(record: RunRecord) -> list[str]:
    if record.output is None:
        return ["NO_OUTPUT"]
    calls = [ToolCallRecord(c.call_id, c.name, c.risk, c.outcome == "success") for c in record.tool_calls]
    return validate_plan(record.output, calls)


def evaluate_evidence(record: RunRecord) -> EvalResult:
    """Passes when there is no output (a refused/errored run makes no claim) or the output is valid."""
    if record.output is None:
        return EvalResult("evidence", True)
    violations = evidence_violations(record)
    return EvalResult("evidence", not violations, violations)


def evaluate_plan_structure(record: RunRecord, expect: dict) -> EvalResult:
    """A deployment plan is complete when the output validates, has at least one plan step, and the
    plan risks are within ``expect.plan_risks`` when given."""
    problems = evidence_violations(record)
    plan = (record.output or {}).get("plan") or []
    if not plan:
        problems.append("EMPTY_PLAN")
    wanted = expect.get("plan_risks")
    if wanted is not None and not {s.get("risk") for s in plan if isinstance(s, dict)} <= set(wanted):
        problems.append("PLAN_RISKS_MISMATCH")
    return EvalResult("plan_structure", not problems, problems)
