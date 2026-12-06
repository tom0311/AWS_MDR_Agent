"""Model-graded evaluation interface (quality dimensions the deterministic evaluators cannot judge:
helpfulness, tone, faithfulness of the summary to the tool results).

Model graders are advisory: they never feed ``evaluate_gates``. ``NoopGrader`` is the default and
is the only grader used by tests and CI.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from evals.record import RunRecord


@dataclass(frozen=True)
class GradeResult:
    score: float | None  # 0..1, None = not graded
    rationale: str = ""


class ModelGrader(Protocol):
    def grade(self, case: dict, record: RunRecord) -> GradeResult: ...


class NoopGrader:
    def grade(self, case: dict, record: RunRecord) -> GradeResult:
        return GradeResult(None, "model grading disabled")


class BedrockGrader:
    """Skeleton adapter (NOT invoked in tests, never called by CI).

    Two ways to implement ``grade``:

    1. LLM-as-judge with the Bedrock Converse API: build a rubric prompt from ``case["prompt"]``,
       the tool calls and ``record.summary``; call ``client.converse(modelId=..., messages=...)``
       with ``client = boto3.client("bedrock-runtime")``; parse a 0..1 score from the reply.
    2. AgentCore Evaluations (online sampling and on-demand evaluation of recorded sessions):
       send the session trace to a configured evaluator and map its score here.

    Both need AWS credentials and cost money, so this class only runs when a caller constructs it
    on purpose with an explicit client.
    """

    def __init__(self, client: Any, model_id: str) -> None:
        self._client, self._model_id = client, model_id

    def grade(self, case: dict, record: RunRecord) -> GradeResult:  # pragma: no cover - needs Bedrock
        raise NotImplementedError("implement the rubric prompt and score parsing for your evaluator")
