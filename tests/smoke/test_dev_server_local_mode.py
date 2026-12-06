"""LOCAL_MODE wizard smoke test through the real Dev_Server app (task 9.3; Requirements 6.5, 14.1)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import dev_server
from mdr_core.config import Settings

SNAPSHOTS = json.loads((Path(__file__).parents[1] / "fixtures" / "local_mode_snapshots.json").read_text("utf-8"))
UNSTABLE = {"externalId", "timestamp", "expiration", "generatedAt", "startTime", "elapsedTotal"}
WIZARD = ["auth", "verify", "deploy_p1", "deploy_p2", "deploy_p3", "deploy_p4", "status_all", "check_p1",
          "check_p2", "check_p3"]
# Fields each wizard page reads (frontend/src/services/useDeployment.ts and pages/*.tsx).
REQUIRED_FIELDS = {
    "auth": {"deploymentId", "externalId", "roleArn", "templateUrl"},
    "verify": {"connected", "roleArn"},
    "deploy_p1": {"phase", "status"}, "deploy_p2": {"phase", "status"}, "deploy_p3": {"phase", "status"},
    "deploy_p4": {"phase", "status"},
    "status_all": {"deploymentId", "connected", "phases"},
    "check_p1": {"rootMfa", "iamAdmin", "cloudtrail", "config", "vpc_flow_logs", "budgets", "allReady"},
    "check_p2": {"guardduty", "securityhub", "standards", "allReady"},
    "check_p3": {"snsTopic", "subscriptions", "highSeverityRule", "mediumSeverityRule", "allReady"},
}


def scrub(v):
    if isinstance(v, dict):
        return {k: ("<unstable>" if k in UNSTABLE else scrub(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


@pytest.fixture
def client(tmp_path):
    s = Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json"), "MDR_ENABLE_DESTRUCTIVE_API": "true"})
    return TestClient(dev_server.create_app(s))


def _send(client, snap):
    return client.request(snap["method"], snap["path"], json=snap["request"]) if snap["request"] is not None \
        else client.request(snap["method"], snap["path"])


def test_wizard_flow(client) -> None:
    with patch("boto3.client") as boto_client, patch("boto3.session.Session") as session:
        for key in WIZARD:
            snap = SNAPSHOTS[key]
            resp = _send(client, snap)
            assert resp.status_code == 200, (key, resp.json())
            body = resp.json()
            assert REQUIRED_FIELDS[key] <= set(body), key
            assert scrub(body) == snap["body"], key
    boto_client.assert_not_called()
    session.assert_not_called()


def test_full_snapshot_sequence(client) -> None:
    for key, snap in SNAPSHOTS.items():
        resp = _send(client, snap)
        assert resp.status_code == snap["status"], key
        if snap["compare"] == "exact":
            assert scrub(resp.json()) == snap["body"], key
        else:
            assert set(resp.json()) == set(snap["body"]), key


def test_state_survives_app_restart(tmp_path) -> None:
    s = Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")})
    first = TestClient(dev_server.create_app(s))
    first.post("/api/auth", json={"accountId": "123456789012", "region": "us-east-1"})
    first.post("/api/deploy/p1", json={"deploymentId": "deploy-123456789012-us-east-1"})
    second = TestClient(dev_server.create_app(s))
    assert second.get("/api/status/all").json()["phases"]["p1"] == "done"
