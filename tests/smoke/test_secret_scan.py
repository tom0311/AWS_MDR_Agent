"""No new secrets in tracked files (task 11.1; Requirement 13.3).

``.secrets.baseline`` lists the reviewed test fixtures (AWS documentation example
keys, moto placeholders, fabricated tokens), all marked ``is_secret: false``. Any
finding not in the baseline fails this test.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _hook() -> str:
    exe = Path(sys.executable).with_name("detect-secrets-hook")
    if exe.exists():
        return str(exe)
    found = shutil.which("detect-secrets-hook")
    if not found:
        pytest.fail("detect-secrets is not installed (pip install -r requirements-dev.txt)")
    return found


def test_baseline_entries_reviewed() -> None:
    data = json.loads((ROOT / ".secrets.baseline").read_text())
    entries = [i for items in data["results"].values() for i in items]
    assert entries and all(i.get("is_secret") is False for i in entries)
    assert all(path.startswith("tests/") for path in data["results"])


def test_no_new_secrets_in_tracked_files() -> None:
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    files = [f for f in files if (ROOT / f).is_file()]
    out = subprocess.run([_hook(), "--baseline", ".secrets.baseline", *files], cwd=ROOT, capture_output=True,
                         text=True)
    assert out.returncode == 0, out.stdout + out.stderr
