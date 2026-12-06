"""LOCAL_MODE simulator matches the legacy Dev_Server snapshots (task 6.2; Requirement 2.8)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mdr_core.aws.client_factory import ForbiddenClientFactory
from mdr_core.config import Settings
from mdr_core.contract.api_contract import find_route
from mdr_core.http.router import HttpRequest, dispatch
from mdr_core.local_mode import simulator
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.runtime import Runtime

SNAPSHOTS = json.loads((Path(__file__).parents[1] / "fixtures" / "local_mode_snapshots.json").read_text("utf-8"))
UNSTABLE = {"externalId", "timestamp", "expiration", "generatedAt", "startTime", "elapsedTotal"}


def scrub(v):
    if isinstance(v, dict):
        return {k: ("<unstable>" if k in UNSTABLE else scrub(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [scrub(x) for x in v]
    return v


def keys_of(v):
    if isinstance(v, dict):
        return {k: keys_of(x) for k, x in v.items()}
    if isinstance(v, list):
        return [keys_of(v[0])] if v else []
    return type(v).__name__


@pytest.fixture
def runtime(tmp_path: Path) -> Runtime:
    aws = ForbiddenClientFactory()
    return Runtime(settings=Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")}),
                   repo=LocalJsonRepository(tmp_path / "s.json"), aws=aws)


def test_operations_cover_contract() -> None:
    from mdr_core.contract.api_contract import OPERATION_NAMES

    assert set(simulator.OPERATIONS) == set(OPERATION_NAMES)


def test_sequence_matches_snapshots(runtime: Runtime) -> None:
    for key, snap in SNAPSHOTS.items():
        path = snap["path"].removeprefix("/api")
        body = json.dumps(snap["request"]) if snap["request"] is not None else None
        resp = dispatch(HttpRequest(method=snap["method"], path=path, body=body), handlers=simulator.OPERATIONS,
                        runtime=runtime)
        assert resp.status == snap["status"], key
        if snap["compare"] == "exact":
            assert scrub(resp.body) == snap["body"], key
        else:
            assert keys_of(resp.body).keys() == keys_of(snap["body"]).keys(), key
    assert runtime.aws.calls == []


def test_simulated_acceptance_report_uses_simulated_data(runtime: Runtime) -> None:
    route, params = find_route("POST", "/report")
    resp = dispatch(HttpRequest(method="POST", path="/report", body='{"reportType": "acceptance"}'),
                    handlers=simulator.OPERATIONS, runtime=runtime)
    assert resp.body["summary"]["healthChecks"] == "6/6 通过"
    assert resp.body["summary"]["overallScore"] == 72
    assert runtime.aws.calls == []


def test_state_persists_in_repository(runtime: Runtime) -> None:
    dispatch(HttpRequest(method="POST", path="/auth", body='{"accountId": "123456789012", "region": "us-east-1"}'),
             handlers=simulator.OPERATIONS, runtime=runtime)
    dispatch(HttpRequest(method="POST", path="/deploy/p2", body='{"deploymentId": "deploy-123456789012-us-east-1"}'),
             handlers=simulator.OPERATIONS, runtime=runtime)
    fresh = LocalJsonRepository(runtime.repo.path)
    assert fresh.list_phase_statuses("deploy-123456789012-us-east-1")["p2"] == "done"
