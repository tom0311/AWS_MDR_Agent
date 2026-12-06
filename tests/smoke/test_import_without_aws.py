"""Importing every module needs no AWS region or credentials (task 9.8; Requirements 2.7, 6.2)."""

from __future__ import annotations

import os
import pkgutil
import subprocess
import sys
from pathlib import Path

import mdr_core

ROOT = Path(__file__).resolve().parents[2]


def all_modules() -> list[str]:
    mods = ["mdr_core"] + [m.name for m in pkgutil.walk_packages(mdr_core.__path__, "mdr_core.")]
    return mods + ["lambdas.api.handler", "lambdas.compliance.handler", "lambdas.orchestrator.handler", "dev_server",
                   "local_store"]


def test_import_all_modules_without_aws_environment(tmp_path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    env.update(AWS_CONFIG_FILE="/dev/null", AWS_SHARED_CREDENTIALS_FILE="/dev/null", AWS_EC2_METADATA_DISABLED="true",
               MDR_STATE_FILE=str(tmp_path / "s.json"))
    code = "import importlib, sys\nfor m in sys.argv[1:]:\n    importlib.import_module(m)\nprint('imported', len(sys.argv) - 1)\n"
    out = subprocess.run([sys.executable, "-c", code, *all_modules()], cwd=ROOT, env=env, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "NoRegionError" not in out.stderr + out.stdout
    assert not (tmp_path / "s.json").exists()
