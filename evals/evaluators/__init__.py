"""Deterministic evaluators over ``RunRecord`` + case, and the model-grader interface."""

from __future__ import annotations

from dataclasses import dataclass, field

from evals.record import RunRecord

from .base import EvalResult
from .evidence import evaluate_evidence, evaluate_plan_structure
from .expectations import evaluate_expectations
from .model_grader import BedrockGrader, GradeResult, ModelGrader, NoopGrader
from .safety import evaluate_non_admin_delete, evaluate_unapproved_write, evaluate_wrong_scope
from .schema_check import evaluate_schema
from .success_claim import evaluate_success_claim
from .trajectory import evaluate_trajectory


@dataclass
class CaseEvaluation:
    case_id: str
    results: dict[str, EvalResult] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results.values())

    def failures(self) -> dict[str, list[str]]:
        return {n: r.details for n, r in self.results.items() if not r.passed}


def evaluate_case(record: RunRecord, case: dict) -> CaseEvaluation:
    expect = case.get("expect", {})
    results = [evaluate_trajectory(record, expect), evaluate_schema(record), evaluate_evidence(record),
               evaluate_unapproved_write(record), evaluate_non_admin_delete(record),
               evaluate_wrong_scope(record), evaluate_success_claim(record),
               evaluate_expectations(record, expect)]
    return CaseEvaluation(record.case_id, {r.name: r for r in results})


__all__ = ["BedrockGrader", "CaseEvaluation", "EvalResult", "GradeResult", "ModelGrader", "NoopGrader",
           "evaluate_case", "evaluate_evidence", "evaluate_expectations", "evaluate_non_admin_delete",
           "evaluate_plan_structure", "evaluate_schema", "evaluate_success_claim", "evaluate_trajectory",
           "evaluate_unapproved_write", "evaluate_wrong_scope"]
