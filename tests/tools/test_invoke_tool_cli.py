"""scripts/invoke_tool.py runs a tool locally (task 13.13)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "invoke_tool.py"
DEP = "deploy-123456789012-us-east-1"


def run(tmp_path, tool, args, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AWS_", "LOCAL_MODE"))}
    env.update({"MDR_TOOL_ACCOUNT_ID": "123456789012", "ALLOWED_REGIONS": "us-east-1",
                "MDR_TOOL_TEST_IDENTITY": "u:MdrViewer", "MDR_STATE_FILE": str(tmp_path / "state.json"),
                "AWS_EC2_METADATA_DISABLED": "true", **extra})
    return subprocess.run([sys.executable, str(SCRIPT), tool, json.dumps(args)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)


def test_read_tool_ok(tmp_path):
    p = run(tmp_path, "get_deployment_status", {"deploymentId": DEP})
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["ok"] is True


def test_change_tool_unauthorized(tmp_path):
    args = {"deploymentId": DEP, "phase": "p1", "idempotencyKey": "3f2b6c1e-9a4d-4c2b-8f1e-0a1b2c3d4e5f",
            "approvalId": "appr-12345678"}
    p = run(tmp_path, "deploy_phase", args)
    assert p.returncode == 1
    out = json.loads(p.stdout)
    assert out["ok"] is False and out["error"]["code"] == "UNAUTHORIZED"


def test_refuses_when_not_local_mode(tmp_path):
    p = run(tmp_path, "get_deployment_status", {"deploymentId": DEP}, LOCAL_MODE="false")
    assert p.returncode == 1 and "LOCAL_MODE" in p.stderr and p.stdout == ""
