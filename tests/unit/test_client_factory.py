"""Unit tests for mdr_core.context and mdr_core.aws.client_factory (task 2.9; Requirements 2.7, 2.8, 5.8)."""

from __future__ import annotations

import subprocess
import sys

import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from mdr_core.aws.client_factory import AwsClientFactory, ForbiddenClientFactory
from mdr_core.context import RequestContext
from mdr_core.errors import CALL_ORIGIN_ATTR, CallOrigin, ErrorCode, to_error_envelope


def test_request_context_defaults_and_copy() -> None:
    ctx = RequestContext(deploymentId="deploy-123456789012-us-east-1")
    assert ctx.requestId and ctx.region == ""
    ctx2 = ctx.with_(region="us-west-2")
    assert ctx2.region == "us-west-2" and ctx2.requestId == ctx.requestId and ctx.region == ""


def test_import_creates_no_clients() -> None:
    code = (
        "import os\n"
        "for k in list(os.environ):\n"
        "    if k.startswith('AWS_'): del os.environ[k]\n"
        "import boto3\n"
        "calls = []\n"
        "boto3.client = lambda *a, **k: calls.append(a)\n"
        "boto3.resource = lambda *a, **k: calls.append(a)\n"
        "import mdr_core.aws.client_factory, mdr_core.context, mdr_core.errors, mdr_core.config, mdr_core.redaction\n"
        "assert calls == [], calls\n"
        "print('ok')\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0 and "ok" in out.stdout, out.stderr


def test_client_error_carries_call_origin() -> None:
    factory = AwsClientFactory(default_region="us-east-1", target_account_default=True)
    client = factory.client("guardduty")
    with Stubber(client) as stub:
        stub.add_client_error("list_detectors", service_error_code="AccessDeniedException", http_status_code=403)
        with pytest.raises(ClientError) as info:
            client.list_detectors()
    origin = getattr(info.value, CALL_ORIGIN_ATTR)
    assert origin == CallOrigin("guardduty:ListDetectors", target_account=True)
    status, body = to_error_envelope(info.value, "r")
    assert body["code"] == ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED.value and status == 403


def test_platform_client_error_is_aws_call_failed() -> None:
    client = AwsClientFactory(default_region="us-east-1").client("dynamodb")
    with Stubber(client) as stub:
        stub.add_client_error("get_item", service_error_code="AccessDeniedException", http_status_code=400)
        with pytest.raises(ClientError) as info:
            client.get_item(TableName="t", Key={"k": {"S": "v"}})
    assert getattr(info.value, CALL_ORIGIN_ATTR) == CallOrigin("dynamodb:GetItem", target_account=False)
    assert to_error_envelope(info.value)[1]["code"] == "AWS_CALL_FAILED"


def test_assume_role_error_origin() -> None:
    client = AwsClientFactory(default_region="us-east-1").client("sts")
    with Stubber(client) as stub:
        stub.add_client_error("assume_role", service_error_code="AccessDenied", http_status_code=403)
        with pytest.raises(ClientError) as info:
            client.assume_role(RoleArn="arn:aws:iam::123456789012:role/MDR-CrossAccount-Role", RoleSessionName="MDR-Tool-Verify")
    assert getattr(info.value, CALL_ORIGIN_ATTR).operation == "sts:AssumeRole"
    assert to_error_envelope(info.value)[1]["code"] == "TARGET_ACCOUNT_ACCESS_FAILED"


def test_resource_client_is_tagged(moto_aws) -> None:
    res = AwsClientFactory().resource("dynamodb")
    with pytest.raises(ClientError) as info:
        res.Table("missing").get_item(Key={"deploymentId": "x"})
    assert getattr(info.value, CALL_ORIGIN_ATTR).operation == "dynamodb:GetItem"


def test_region_resolution(monkeypatch) -> None:
    assert AwsClientFactory(default_region="eu-west-1").region_name() == "eu-west-1"
    assert AwsClientFactory().region_name("ap-southeast-1") == "ap-southeast-1"
    assert AwsClientFactory().region_name() == "us-east-1"  # no region configured (conftest)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    assert AwsClientFactory().region_name() == "us-west-2"


def test_forbidden_factory() -> None:
    f = ForbiddenClientFactory()
    with pytest.raises(AssertionError):
        f.client("sts")
    with pytest.raises(AssertionError):
        f.resource("dynamodb")
    assert f.calls == ["client(sts)", "resource(dynamodb)"]
