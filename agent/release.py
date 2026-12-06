"""Release phase state and its validation (tasks 24.4, 24.5; design §15; Req 15.4, 15.5).

SSM ``/mdr/release/current_release_phase`` holds JSON::

    {"current_release_phase": "SHADOW" | "APPROVED_CHANGE" | "FULL_PHASE_DEPLOYMENT" | "DESTRUCTIVE_OPERATIONS",
     "gates": {"<PHASE>": {"internalAccount": "passed"|"pending"|"failed",
                           "pilotAccount": "passed"|"pending"|"failed"}}}

* Write path (release pipeline, ``scripts/release/set_phase.py``): refuse to store a state for
  which ``validate_release_state`` returns ``valid=False``.
* Read path (Agent Runtime, ``effective_stage``): an invalid stored state is executed as its
  ``effective_phase``; an unreadable or malformed parameter is executed as ``SHADOW`` (fail
  closed). The Runtime never runs above the stage whose Gateway policies were deployed
  (``MDR_AGENT_STAGE``), and reports any difference as the ``MDR/Release StageMismatch`` metric.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("mdr.release")

PHASES = ("SHADOW", "APPROVED_CHANGE", "FULL_PHASE_DEPLOYMENT", "DESTRUCTIVE_OPERATIONS")
GATE_VALUES = ("passed", "pending", "failed")
PARAMETER_NAME = "/mdr/release/current_release_phase"
METRIC_NAMESPACE = "MDR/Release"


@dataclass(frozen=True)
class ReleaseDecision:
    valid: bool
    effective_phase: str
    reason: str | None


def _gate(gates: Any, phase: str, key: str) -> str:
    entry = gates.get(phase) if isinstance(gates, Mapping) else None
    value = entry.get(key) if isinstance(entry, Mapping) else None
    return value if value in GATE_VALUES else "pending"


def validate_release_state(phase: Any, gates: Any) -> ReleaseDecision:
    """Design §15. Unknown phase → invalid, effective SHADOW.

    * ``DESTRUCTIVE_OPERATIONS`` needs both of its gates ``passed``; otherwise the effective
      phase is ``FULL_PHASE_DEPLOYMENT`` with reason ``DESTRUCTIVE_GATES_INCOMPLETE``.
    * For every phase up to the current one, ``pilotAccount=passed`` requires
      ``internalAccount=passed`` (internal test account before the pilot account); a violation
      makes the state invalid and the effective phase the one before the offending phase.
    """
    if phase not in PHASES:
        return ReleaseDecision(False, "SHADOW", "UNKNOWN_PHASE")
    for index, name in enumerate(PHASES[: PHASES.index(phase) + 1]):
        if _gate(gates, name, "pilotAccount") == "passed" and _gate(gates, name, "internalAccount") != "passed":
            return ReleaseDecision(False, PHASES[max(index - 1, 0)], "GATE_ORDER_VIOLATION")
    if phase == "DESTRUCTIVE_OPERATIONS" and not (
            _gate(gates, phase, "internalAccount") == "passed" and _gate(gates, phase, "pilotAccount") == "passed"):
        return ReleaseDecision(False, "FULL_PHASE_DEPLOYMENT", "DESTRUCTIVE_GATES_INCOMPLETE")
    return ReleaseDecision(True, phase, None)


def parse_state(raw: Any) -> tuple[Any, Any]:
    """(phase, gates) from the SSM value; malformed input yields (None, {})."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return None, {}
    return data.get("current_release_phase"), data.get("gates") if isinstance(data.get("gates"), dict) else {}


def lower(a: str, b: str) -> str:
    """The less permissive of two phases (unknown counts as SHADOW)."""
    ia = PHASES.index(a) if a in PHASES else 0
    ib = PHASES.index(b) if b in PHASES else 0
    return PHASES[min(ia, ib)]


def emit_mismatch(stored: str, deployed: str, reason: str | None) -> None:
    """CloudWatch Embedded Metric Format line on stdout (extracted from the Runtime log group)."""
    print(json.dumps({
        "_aws": {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": [{
            "Namespace": METRIC_NAMESPACE, "Dimensions": [[]],
            "Metrics": [{"Name": "StageMismatch", "Unit": "Count"}]}]},
        "StageMismatch": 1, "storedPhase": stored, "deployedStage": deployed, "reason": reason or "",
    }), file=sys.stdout, flush=True)


class ReleaseStage:
    """Effective stage for the Agent, re-read from SSM at most every ``ttl`` seconds."""

    def __init__(self, fetch: Callable[[], str] | None, deployed_stage: str, *, ttl: float = 60.0,
                 clock: Callable[[], float] = time.monotonic, on_mismatch=emit_mismatch) -> None:
        self._fetch = fetch
        self._deployed = deployed_stage if deployed_stage in PHASES else "SHADOW"
        self._ttl = ttl
        self._clock = clock
        self._on_mismatch = on_mismatch
        self._cached: tuple[float, str] | None = None

    def _compute(self) -> str:
        if self._fetch is None:
            return self._deployed
        try:
            phase, gates = parse_state(self._fetch())
        except Exception:  # noqa: BLE001 - unreadable parameter: fail closed
            logger.warning("release parameter unreadable; using SHADOW")
            return "SHADOW"
        decision = validate_release_state(phase, gates)
        if not decision.valid:
            logger.warning("invalid release state %s (%s); using %s", phase, decision.reason, decision.effective_phase)
        if decision.effective_phase != self._deployed or not decision.valid:
            self._on_mismatch(str(phase), self._deployed, decision.reason)
        return lower(decision.effective_phase, self._deployed)

    def current(self) -> str:
        now = self._clock()
        if self._cached is None or now - self._cached[0] >= self._ttl:
            self._cached = (now, self._compute())
        return self._cached[1]
