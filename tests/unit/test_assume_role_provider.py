"""AssumeRole credential provider (task 13.6; Requirements 5.8, 8.7, 13.1)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from mdr_core.aws.assume_role import AssumeRoleCredentialProvider, role_arn_for, target_account_factory
from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.errors import CALL_ORIGIN_ATTR, NotFoundError, to_error_envelope
from mdr_core.repositories.local_json import LocalJsonRepository

DEP = "deploy-123456789012-us-east-1"
CREDS = {"AccessKeyId": "ASIAQWERTYUIOPASDFGH", "SecretAccessKey": "A1a" + "x" * 37, "SessionToken": "IQoJ" + "t" * 200,
         "Expiration": datetime(2030, 1, 1, tzinfo=timezone.utc)}


class StubPlatform(AwsClientFactory):
    def __init__(self):
        super().__init__(default_region="us-east-1")
        self.sts = super().client("sts")
        self.stub = Stubber(self.sts)
        self.stub.activate()

    def client(self, service, **kw):
        assert service == "sts" and kw.get("target_account") is False
        return self.sts


@pytest.fixture
def repo(tmp_path):
    r = LocalJsonRepository(tmp_path / "s.json")
    r.put_deployment({"deploymentId": DEP, "externalId": "norvex-mdr-1a2b3c4d-9012"})
    return r


def test_role_arn() -> None:
    assert role_arn_for(DEP) == "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role"
    assert role_arn_for("deploy-123456789012-us-gov-west-1").startswith("arn:aws-us-gov:iam::")


def test_assumes_role_with_record_external_id(repo, caplog) -> None:
    platform = StubPlatform()
    platform.stub.add_response("assume_role", {"Credentials": CREDS}, {
        "RoleArn": "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role", "RoleSessionName": "MDR-Tool",
        "ExternalId": "norvex-mdr-1a2b3c4d-9012", "DurationSeconds": 900})
    provider = AssumeRoleCredentialProvider(DEP, repo, platform)
    with caplog.at_level(logging.DEBUG):
        kwargs = provider.session_kwargs()
        assert provider.session_kwargs() is kwargs  # one AssumeRole per tool call
    assert kwargs["aws_access_key_id"] == CREDS["AccessKeyId"]
    assert "ASIA" not in repr(provider) and CREDS["SecretAccessKey"] not in caplog.text
    assert CREDS["AccessKeyId"] not in json.dumps(repo.get_deployment(DEP))


def test_missing_external_id(tmp_path) -> None:
    with pytest.raises(NotFoundError):
        AssumeRoleCredentialProvider(DEP, LocalJsonRepository(tmp_path / "s.json"), StubPlatform()).session_kwargs()


def test_assume_role_failure_is_target_account_access_failed(repo) -> None:
    platform = StubPlatform()
    platform.stub.add_client_error("assume_role", service_error_code="AccessDenied", http_status_code=403)
    with pytest.raises(ClientError) as info:
        AssumeRoleCredentialProvider(DEP, repo, platform).session_kwargs()
    assert getattr(info.value, CALL_ORIGIN_ATTR).operation == "sts:AssumeRole"
    assert to_error_envelope(info.value)[1]["code"] == "TARGET_ACCOUNT_ACCESS_FAILED"


def test_factory_selection(repo) -> None:
    default = object()
    assert target_account_factory("default", DEP, repo, default) is default
    f = target_account_factory("assume_role", DEP, repo, default)
    assert isinstance(f, AwsClientFactory) and f._target_account_default is True and f.region_name() == "us-east-1"
