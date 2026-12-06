"""Unit tests for the API Lambda handler (task 9.4).

Rewritten: the old tests patched ``lambdas.api.handler.dynamodb``, which no longer
existed. State is injected through ``mdr_core.runtime.set_runtime``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from lambdas.api import handler
from mdr_core import runtime as runtime_mod
from mdr_core.config import Settings
from mdr_core.repositories.dynamodb import DynamoDBRepository
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.runtime import Runtime

DEP = "deploy-123456789012-ap-southeast-1"
ARN = "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role"
LAMBDA_ENV = {"AWS_LAMBDA_FUNCTION_NAME": "MDR-ApiHandler", "LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb",
              "STATE_TABLE_NAME": "MDR-DeploymentState", "MDR_ENABLE_DESTRUCTIVE_API": "false",
              "ALLOWED_ORIGINS": "https://ui.example.com", "TEMPLATES_BUCKET": "tpl"}


class Factory:
    def __init__(self, **clients):
        self.clients = clients

    def client(self, service, **kw):
        return self.clients[service]

    def resource(self, service, **kw):
        return self.clients[service]

    def region_name(self, region=None):
        return region or "us-east-1"


@pytest.fixture
def rt(tmp_path: Path):
    runtime = Runtime(settings=Settings.from_env({**LAMBDA_ENV, "MDR_STATE_FILE": str(tmp_path / "s.json")}),
                      repo=LocalJsonRepository(tmp_path / "s.json"), aws=Factory(), deploy_mode="step_functions",
                      state_machine_arn="arn:aws:states:us-east-1:123456789012:stateMachine:MDR-DeployOrchestrator")
    runtime_mod.set_runtime(runtime)
    yield runtime
    runtime_mod.set_runtime(None)


def event(method, path, body=None, query=None, origin=None):
    headers = {"origin": origin} if origin else {}
    return {"httpMethod": method, "path": path, "queryStringParameters": query, "headers": headers,
            "body": json.dumps(body) if body is not None else None, "requestContext": {"requestId": "apigw-req-1"}}


def invoke(evt):
    resp = handler.lambda_handler(evt, None)
    return resp["statusCode"], json.loads(resp["body"]), resp["headers"]


class TestAuth:
    def test_auth_success(self, rt):
        status, body, headers = invoke(event("POST", "/auth", {"accountId": "123456789012",
                                                                "region": "ap-southeast-1"}))
        assert status == 200 and body["deploymentId"] == DEP and body["roleArn"] == ARN
        assert body["externalId"].startswith("norvex-mdr-")
        assert rt.repo.get_deployment(DEP)["externalId"] == body["externalId"]
        assert headers["Content-Type"] == "application/json"

    @pytest.mark.parametrize("body", [{}, {"accountId": "123456789012"}, {"region": "us-east-1"}])
    def test_auth_missing_params(self, rt, body):
        status, out, _ = invoke(event("POST", "/auth", body))
        assert status == 400 and out["code"] == "VALIDATION_FAILED" and out["requestId"] == "apigw-req-1"


class TestRouting:
    def test_not_found(self, rt):
        status, body, _ = invoke(event("GET", "/unknown"))
        assert status == 404 and body["code"] == "NOT_FOUND"

    def test_deploy_starts_step_functions(self, rt):
        sfn = MagicMock()
        sfn.start_execution.return_value = {"executionArn": "arn:aws:states:us-east-1:1:execution:x"}
        rt.aws = Factory(stepfunctions=sfn)
        status, body, _ = invoke(event("POST", "/deploy/p1", {"deploymentId": DEP}))
        assert status == 200 and body == {"executionArn": "arn:aws:states:us-east-1:1:execution:x", "phase": "p1",
                                          "status": "running"}
        kw = sfn.start_execution.call_args.kwargs
        assert kw["stateMachineArn"] == rt.state_machine_arn
        assert json.loads(kw["input"]) == {"phase": "p1", "deploymentId": DEP, "params": {}}
        assert rt.repo.list_phase_statuses(DEP)["p1"] == "running"

    def test_routes_previously_missing_now_served(self, rt):
        # /status/* and /cleanup/status only read state.
        assert invoke(event("GET", "/status/all"))[0] == 200
        assert invoke(event("GET", "/cleanup/status"))[0] == 200


class TestVerify:
    def test_verify_success(self, rt):
        ext = invoke(event("POST", "/auth", {"accountId": "123456789012", "region": "ap-southeast-1"}))[1]["externalId"]
        sts = MagicMock()
        sts.assume_role.return_value = {"Credentials": {"AccessKeyId": "ASIAQWERTYUIOPASDFGH",
                                                        "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc)}}
        rt.aws = Factory(sts=sts)
        status, body, _ = invoke(event("POST", "/verify", {"roleArn": ARN, "externalId": ext, "deploymentId": DEP}))
        assert status == 200 and body["connected"] is True and "ASIA" not in json.dumps(body)
        assert rt.repo.get_deployment(DEP)["status"] == "connected"

    def test_verify_failure(self, rt):
        from mdr_core.errors import CALL_ORIGIN_ATTR, CallOrigin

        err = ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "AssumeRole")
        setattr(err, CALL_ORIGIN_ATTR, CallOrigin("sts:AssumeRole"))
        sts = MagicMock()
        sts.assume_role.side_effect = err
        rt.aws = Factory(sts=sts)
        status, body, _ = invoke(event("POST", "/verify", {"roleArn": ARN, "externalId": "norvex-mdr-1a2b3c4d-9012"}))
        assert status == 403 and body["code"] == "TARGET_ACCOUNT_ACCESS_FAILED"
        assert body["error"] == body["message"]


class TestProductionGuards:
    @pytest.mark.parametrize("path", ["/cleanup", "/cleanup/retry"])
    def test_destructive_routes_disabled(self, rt, path):
        status, body, _ = invoke(event("POST", path, {}))
        assert status == 403 and body["code"] == "OPERATION_DISABLED"

    def test_cors_echoes_only_allowed_origin(self, rt):
        _, _, headers = invoke(event("GET", "/status/all", origin="https://ui.example.com"))
        assert headers["Access-Control-Allow-Origin"] == "https://ui.example.com"
        _, _, headers = invoke(event("GET", "/status/all", origin="https://evil.example.com"))
        assert "Access-Control-Allow-Origin" not in headers


def test_dynamodb_failure_returns_502_without_local_file(tmp_path, monkeypatch):
    state = tmp_path / "s.json"
    for k, v in {**LAMBDA_ENV, "MDR_STATE_FILE": str(state)}.items():
        monkeypatch.setenv(k, v)
    table = MagicMock()
    for name in ("get_item", "put_item", "update_item", "scan"):
        getattr(table, name).side_effect = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}},
                                                       name)
    aws = MagicMock()
    aws.resource.return_value.Table.return_value = table
    settings = Settings.from_env()
    runtime_mod.set_runtime(Runtime(settings=settings, repo=DynamoDBRepository("MDR-DeploymentState", aws), aws=aws,
                                    deploy_mode="step_functions"))
    try:
        status, body, _ = invoke(event("GET", "/status/all"))
    finally:
        runtime_mod.set_runtime(None)
    assert status == 502 and body["code"] == "AWS_CALL_FAILED"
    assert not state.exists()


def test_handler_source_has_no_legacy_imports():
    source = Path(handler.__file__).read_text(encoding="utf-8")
    assert "sys.path.insert" not in source and "import local_store" not in source
    assert "boto3.client(" not in source
