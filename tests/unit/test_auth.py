"""Unit tests for mdr_core.services.auth (task 6.3; Requirements 2.1, 5.8, 13.1)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from botocore.stub import Stubber

from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.config import Settings
from mdr_core.http.router import HttpRequest, dispatch
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.runtime import Runtime
from mdr_core.services import auth

DEP = "deploy-123456789012-us-east-1"
ARN = "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role"
HANDLERS = {"initialize_auth": auth.initialize_auth, "verify_connection": auth.verify_connection}


class StubFactory(AwsClientFactory):
    """Real botocore clients wrapped in Stubbers, created on demand."""

    def __init__(self):
        super().__init__(default_region="us-east-1")
        self.stubs: dict[str, Stubber] = {}
        self.clients: dict[str, object] = {}

    def client(self, service, **kw):
        if service not in self.clients:
            c = super().client(service, **kw)
            self.clients[service] = c
            self.stubs[service] = Stubber(c)
            self.stubs[service].activate()
        return self.clients[service]


@pytest.fixture
def rt(tmp_path: Path) -> Runtime:
    return Runtime(settings=Settings.from_env({"LOCAL_MODE": "false"}), repo=LocalJsonRepository(tmp_path / "s.json"),
                   aws=StubFactory())


def call(rt, path, body):
    return dispatch(HttpRequest(method="POST", path=path, body=json.dumps(body), request_id="r"), handlers=HANDLERS,
                    runtime=rt)


def test_initialize_creates_record_and_external_id(rt) -> None:
    resp = call(rt, "/auth", {"accountId": "123456789012", "region": "us-east-1"})
    assert resp.status == 200
    body = resp.body
    assert body["deploymentId"] == DEP and body["roleArn"] == ARN
    assert body["externalId"].startswith("norvex-mdr-") and body["externalId"].endswith("-9012")
    assert "recovered" not in body
    rec = rt.repo.get_deployment(DEP)
    assert rec["externalId"] == body["externalId"] and rec["status"] == "authorizing"
    assert rec["phases"] == {p: "pending" for p in ("p1", "p2", "p3", "p4", "p5")}


def test_initialize_recovers_existing_external_id(rt) -> None:
    first = call(rt, "/auth", {"accountId": "123456789012", "region": "us-east-1"}).body
    rt.repo.update_phase(DEP, "p1", "done")
    second = call(rt, "/auth", {"accountId": "123456789012", "region": "us-east-1"}).body
    assert second["externalId"] == first["externalId"] and second["recovered"] is True
    assert rt.repo.list_phase_statuses(DEP)["p1"] == "done"


def test_initialize_adds_external_id_to_record_without_one(rt) -> None:
    rt.repo.update_phase(DEP, "p1", "running")
    body = call(rt, "/auth", {"accountId": "123456789012", "region": "us-east-1"}).body
    assert rt.repo.get_deployment(DEP)["externalId"] == body["externalId"]


def _seed(rt) -> str:
    return call(rt, "/auth", {"accountId": "123456789012", "region": "us-east-1"}).body["externalId"]


def test_verify_success_returns_no_credentials(rt) -> None:
    ext = _seed(rt)
    sts = rt.aws.client("sts")
    rt.aws.stubs["sts"].add_response("assume_role", {
        "Credentials": {"AccessKeyId": "ASIAQWERTYUIOPASDFGH", "SecretAccessKey": "s" * 40,
                        "SessionToken": "t" * 120, "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc)},
        "AssumedRoleUser": {"AssumedRoleId": "AROA123456789EXAMPLE:MDR-Tool-Verify",
                            "Arn": "arn:aws:sts::123456789012:assumed-role/MDR-CrossAccount-Role/MDR-Tool-Verify"},
    }, {"RoleArn": ARN, "RoleSessionName": "MDR-Tool-Verify", "ExternalId": ext, "DurationSeconds": 900})
    resp = call(rt, "/verify", {"roleArn": ARN, "externalId": ext, "deploymentId": DEP})
    assert resp.status == 200
    assert set(resp.body) == {"connected", "roleArn", "expiration"}
    assert resp.body["connected"] is True and resp.body["expiration"].startswith("2030-01-01")
    assert "ASIA" not in json.dumps(resp.body)
    assert rt.repo.get_deployment(DEP)["status"] == "connected"
    assert sts is rt.aws.client("sts")


def test_verify_assume_role_denied_is_target_account_access_failed(rt) -> None:
    ext = _seed(rt)
    rt.aws.client("sts")
    rt.aws.stubs["sts"].add_client_error("assume_role", service_error_code="AccessDenied", http_status_code=403)
    resp = call(rt, "/verify", {"roleArn": ARN, "externalId": ext, "deploymentId": DEP})
    assert resp.status == 403 and resp.body["code"] == "TARGET_ACCOUNT_ACCESS_FAILED"
    assert resp.body["details"]["awsErrorCode"] == "AccessDenied"
    assert rt.repo.get_deployment(DEP)["status"] == "authorizing"


def test_verify_rejects_other_account_role(rt) -> None:
    ext = _seed(rt)
    resp = call(rt, "/verify", {"roleArn": "arn:aws:iam::999999999999:role/MDR-CrossAccount-Role",
                                "externalId": ext, "deploymentId": DEP})
    assert resp.status == 403 and resp.body["code"] == "UNAUTHORIZED"
    assert "sts" not in rt.aws.clients


def test_verify_rejects_mismatched_external_id(rt) -> None:
    _seed(rt)
    resp = call(rt, "/verify", {"roleArn": ARN, "externalId": "norvex-mdr-00000000-9012", "deploymentId": DEP})
    assert resp.status == 403 and "sts" not in rt.aws.clients
