"""Deprecated templates and stacks are not on any deployment path (task 9.7; Requirements 2.9, 4.2)."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = ("phase2-detection.yaml", "phase4-response.yaml", "mdr-response", "mdr-detection")


def sources():
    for base in ("lambdas", "mdr_core", "infra"):
        yield from (p for p in (ROOT / base).rglob("*.py") if "__pycache__" not in p.parts)
    yield ROOT / "dev_server.py"


@pytest.mark.parametrize("path", list(sources()), ids=lambda p: str(p.relative_to(ROOT)))
def test_no_deprecated_references(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    hits = [f for f in FORBIDDEN if f in text]
    assert not hits, f"{path.relative_to(ROOT)} references {hits}"


@pytest.mark.parametrize("name", ["phase2-detection.yaml", "phase4-response.yaml"])
def test_templates_marked_deprecated(name: str) -> None:
    assert (ROOT / "templates" / name).read_text(encoding="utf-8").startswith("# DEPRECATED")


def test_api_handler_has_no_legacy_imports() -> None:
    text = (ROOT / "lambdas" / "api" / "handler.py").read_text(encoding="utf-8")
    assert "sys.path.insert" not in text and "import local_store" not in text
