"""Phase 0 engineering baseline smoke tests (task 1.4).

Requirements: 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASELINE_SCRIPT = ROOT / "scripts" / "phase0_baseline.py"
DEFERRED = "推迟到 Requirement 6"

REQUIRED_IGNORES = [".venv/", ".mdr-state.json", "cdk.out/", "node_modules/", ".env"]
REQUIRED_PACKAGES = {"pytest", "hypothesis", "moto", "boto3", "botocore", "fastapi", "uvicorn", "httpx",
                     "aws-cdk-lib", "constructs", "aws-cdk.aws-lambda-python-alpha"}


@pytest.mark.parametrize("path", REQUIRED_IGNORES)
def test_gitignore_covers_required_entries(path: str) -> None:
    rc = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", path]).returncode
    assert rc == 0, f"{path} is not ignored by .gitignore"


def test_requirements_dev_pins_every_dependency() -> None:
    lines = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
    deps = [l.strip() for l in lines if l.strip() and not l.strip().startswith(("#", "-r"))]
    assert deps, "requirements-dev.txt has no dependency lines"
    names = set()
    for dep in deps:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+(\[[A-Za-z0-9_,\-]+\])?==[A-Za-z0-9_.\-]+", dep), f"not pinned with ==: {dep}"
        names.add(re.split(r"[\[=]", dep, maxsplit=1)[0].lower())
    missing = {p.lower() for p in REQUIRED_PACKAGES} - names
    assert not missing, f"missing packages: {sorted(missing)}"


def test_baseline_record_has_four_checks() -> None:
    text = (ROOT / "docs" / "baseline" / "phase0-baseline.md").read_text(encoding="utf-8")
    for name in ("pytest", "npm run lint", "npm run build", "cdk synth"):
        assert f"| {name} |" in text, f"baseline summary missing {name}"


def test_baseline_script_lists_failures_and_continues(tmp_path: Path) -> None:
    failing = tmp_path / "test_always_fails.py"
    failing.write_text("def test_boom():\n    assert 1 == 2, 'intentional failure'\n", encoding="utf-8")
    out = tmp_path / "baseline.md"
    py = sys.executable
    cmd = [
        py, str(BASELINE_SCRIPT),
        "--output", str(out),
        "--log-dir", str(tmp_path / "logs"),
        "--pytest-args", f"{failing} -p no:cacheprovider",
        "--skip-npm-ci",
        "--lint-cmd", f"{py} -c \"print('lint ok')\"",
        "--build-cmd", f"{py} -c \"import sys; print('src/App.tsx(1,1): error TS2304: Cannot find name x'); sys.exit(2)\"",
        "--synth-cmd", f"{py} -c \"print('synth ok')\"",
    ]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr
    text = out.read_text(encoding="utf-8")

    # The failing pytest case is listed individually and marked deferred.
    failure_lines = [l for l in text.splitlines() if l.lstrip().startswith("- [") and "test_boom" in l]
    assert failure_lines, text
    assert all(DEFERRED in l for l in failure_lines)
    assert "| pytest | 失败 |" in text

    # The other three checks still ran and were recorded.
    assert "| npm run lint | 通过 |" in text
    assert "| npm run build | 失败 |" in text
    assert "| cdk synth | 通过 |" in text
    assert any("error TS2304" in l and DEFERRED in l for l in text.splitlines())
