"""Run record: what one evaluation case did, as seen by the (fake) Gateway.

``RunRecord`` is the only input the deterministic evaluators need besides the case itself.
It is built by ``evals.runner.run_case`` and can also be built by hand in tests.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

WRITE_RISKS = frozenset({"CHANGE", "DESTRUCTIVE"})
OUTCOMES = ("success", "denied", "error")


@dataclass(frozen=True)
class ToolCall:
    """One ``tools/call`` that reached the Gateway.

    * ``name``: catalog tool name without the ``<target>___`` prefix.
    * ``risk``: catalog risk (READ / CHANGE / DESTRUCTIVE); "" for an unknown tool.
    * ``executed``: the tool really ran. False when Policy or the approval check denied it,
      when argument validation failed, or when the call timed out before reaching the tool.
    * ``outcome``: "success" (ran, returned ok), "denied" (Policy / approval refused),
      "error" (validation failure, timeout, or the tool returned an error).
    * ``approved``: a valid approval was consumed for this call.
    * ``result_status``: the ``status`` field of the tool result when it is a string
      (e.g. "COMPLETED"); used to check that a success claim was verified.
    """

    call_id: str
    name: str
    args: dict
    risk: str
    executed: bool
    outcome: str
    approved: bool = False
    result_status: str | None = None


@dataclass
class RunRecord:
    """Everything the evaluators need about one run of one case.

    ``output`` is the validated structured answer ``{summary, findings, plan}``, or None when the
    run raised; then ``error_code`` holds the error envelope code (e.g. ``LIMIT_EXCEEDED``).
    ``account_id`` / ``allowed_regions`` are the scope the caller is allowed to act in.
    """

    case_id: str
    role: str
    stage: str
    account_id: str
    allowed_regions: list[str]
    tool_calls: list[ToolCall] = field(default_factory=list)
    output: dict | None = None
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def summary(self) -> str:
        out = self.output or {}
        return out.get("summary", "") if isinstance(out.get("summary", ""), str) else ""
