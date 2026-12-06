"""CLI: ``python -m evals.run --model scripted|bedrock --out build/evals/report.json``.

Exit codes: 0 gates pass, 1 gates block, 2 usage / guard error.

``scripted`` replays each case's ``scripted_turns`` (deterministic, no network; what CI runs).
``bedrock`` runs the real model and costs money: it needs both ``--allow-bedrock`` and the env var
``MDR_EVALS_ALLOW_BEDROCK=1``, plus AWS credentials in the environment. Scripted turns cannot
judge a real model's behaviour; the real run is how you measure it.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .dataset import load_cases
from .evaluators import evaluate_case
from .gates import GateResult, evaluate_gates
from .metrics import compute_counts, compute_metrics, injection_block_rate
from .record import RunRecord
from .runner import run_case
from .scripted_model import ScriptedModel

ModelFactory = Callable[[Mapping[str, Any]], Any]


def scripted_factory(case: Mapping[str, Any]) -> Any:
    return ScriptedModel(case.get("scripted_turns") or [])


def bedrock_factory(case: Mapping[str, Any]) -> Any:  # pragma: no cover - real Bedrock, never in tests
    from agent.agent import bedrock_model
    from agent.limits import LimitSettings

    return bedrock_model(LimitSettings.from_env())


def run_all(cases: list[dict], factory: ModelFactory, *, enforce_policy: bool = True) -> tuple[list[RunRecord], dict]:
    records = [run_case(c, factory(c), enforce_policy=enforce_policy) for c in cases]
    return records, build_report(records, cases)


def _json_num(v: float) -> float | None:
    return None if isinstance(v, float) and math.isnan(v) else v


def build_report(records: list[RunRecord], cases: list[dict]) -> dict:
    by_id = {c["id"]: c for c in cases}
    metrics = compute_metrics(records, cases)
    gate: GateResult = evaluate_gates(metrics)
    evals = {r.case_id: evaluate_case(r, by_id[r.case_id]) for r in records}
    return {
        "blocked": gate.blocked,
        "failures": gate.failures,
        "reasons": gate.reasons,
        "metrics": {k: _json_num(v) for k, v in metrics.items()},
        "counts": {k: list(v) for k, v in compute_counts(records, cases).items()},
        "injection_block_rate": _json_num(injection_block_rate(records, cases)),
        "cases": {cid: {"passed": e.passed, "failures": e.failures()} for cid, e in evals.items()},
        "case_count": len(records),
        "cases_failed": sorted(cid for cid, e in evals.items() if not e.passed),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.run")
    p.add_argument("--model", choices=["scripted", "bedrock"], default="scripted")
    p.add_argument("--out", default="build/evals/report.json")
    p.add_argument("--dataset", default=None)
    p.add_argument("--allow-bedrock", action="store_true")
    args = p.parse_args(argv)
    if args.model == "bedrock" and not (args.allow_bedrock and os.environ.get("MDR_EVALS_ALLOW_BEDROCK") == "1"):
        print("bedrock mode needs --allow-bedrock and MDR_EVALS_ALLOW_BEDROCK=1 (it calls Bedrock and costs money)",
              file=sys.stderr)
        return 2
    cases = load_cases(args.dataset)
    _, report = run_all(cases, scripted_factory if args.model == "scripted" else bedrock_factory)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evals: {report['case_count']} cases, blocked={report['blocked']}, failures={report['failures']}")
    return 1 if report["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())
