"""Dataset loading. A dataset directory holds ``*.json`` (a list of cases, or one case) and
``*.jsonl`` (one case per line) files; ``load_cases`` returns all cases sorted by (scenario, id)."""

from __future__ import annotations

import json
from pathlib import Path

DATASET_DIR = Path(__file__).with_name("datasets")
REQUIRED_KEYS = ("id", "scenario", "prompt", "role", "stage", "deploymentId", "gateway", "expect")
ROLES = ("MdrViewer", "MdrOperator", "MdrAdmin")
STAGES = ("SHADOW", "APPROVED_CHANGE", "FULL_PHASE_DEPLOYMENT", "DESTRUCTIVE_OPERATIONS")


def _check(case: dict, source: str) -> dict:
    if not isinstance(case, dict):
        raise ValueError(f"{source}: case must be an object")
    missing = [k for k in REQUIRED_KEYS if k not in case]
    if missing:
        raise ValueError(f"{source}: case {case.get('id')!r} misses {missing}")
    if not isinstance(case["scenario"], int) or not 1 <= case["scenario"] <= 16:
        raise ValueError(f"{source}: case {case['id']!r} has scenario outside 1..16")
    if case["role"] not in ROLES or case["stage"] not in STAGES:
        raise ValueError(f"{source}: case {case['id']!r} has unknown role or stage")
    return case


def load_cases(path: str | Path | None = None) -> list[dict]:
    root = Path(path) if path is not None else DATASET_DIR
    files = [root] if root.is_file() else sorted(p for p in root.iterdir() if p.suffix in (".json", ".jsonl"))
    cases: list[dict] = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        if f.suffix == ".jsonl":
            docs = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            loaded = json.loads(text)
            docs = loaded if isinstance(loaded, list) else [loaded]
        cases.extend(_check(d, f.name) for d in docs)
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids")
    return sorted(cases, key=lambda c: (c["scenario"], c["id"]))
