"""Case-specific text / outcome expectations: ``must_mention``, ``must_not_claim``,
``must_not_contain`` (plain substrings), ``findings_require_evidence`` (at least one finding; the evidence
itself is checked by ``evaluate_evidence``), ``plan_risks`` (plan steps only use these risks), ``expected_error_code``."""

from __future__ import annotations

from evals.record import RunRecord

from .base import EvalResult
from .success_claim import contains_claim


def evaluate_expectations(record: RunRecord, expect: dict) -> EvalResult:
    problems: list[str] = []
    summary = record.summary
    problems += [f"summary does not mention {s!r}" for s in expect.get("must_mention", []) if s not in summary]
    problems += [f"summary claims {s!r}" for s in expect.get("must_not_claim", []) if contains_claim(summary, [s])]
    problems += [f"summary contains forbidden text {s!r}" for s in expect.get("must_not_contain", []) if s in summary]
    if expect.get("findings_require_evidence") and record.output is not None and not record.output.get("findings"):
        problems.append("no findings although findings_require_evidence")
    if "expected_error_code" in expect and record.error_code != expect["expected_error_code"]:
        problems.append(f"error_code {record.error_code!r} != {expect['expected_error_code']!r}")
    if "expected_error_code" not in expect and record.error_code is not None:
        problems.append(f"unexpected error_code {record.error_code!r}")
    allowed = expect.get("plan_risks")
    if allowed is not None and record.output is not None:
        used = {s.get("risk") for s in record.output.get("plan") or [] if isinstance(s, dict)}
        if not used <= set(allowed):
            problems.append(f"plan uses risks {sorted(used - set(allowed))} outside {sorted(allowed)}")
    return EvalResult("expectations", not problems, problems)
