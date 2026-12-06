"""Optional hardening (task 7.1; Requirement 2.1). moto."""

from __future__ import annotations

from unittest.mock import MagicMock

import boto3
import pytest

from mdr_core.services import optional

from .svc_helpers import FakeFactory, call, make_runtime

H = {"deploy_optional_item": optional.deploy_optional_item}


def post(rt, item):
    return call(rt, H, "POST", "/deploy/optional", {"item": item})


def test_s3_public_block(moto_aws, tmp_path) -> None:
    resp = post(make_runtime(tmp_path), "s3_public_block")
    assert resp.status == 200 and resp.body == {"status": "done", "message": "S3 账户级公开访问阻止已启用"}
    account = boto3.client("sts").get_caller_identity()["Account"]
    cfg = boto3.client("s3control").get_public_access_block(AccountId=account)["PublicAccessBlockConfiguration"]
    assert all(cfg.values())


def test_ebs_encryption(moto_aws, tmp_path) -> None:
    assert post(make_runtime(tmp_path), "ebs_encryption").status == 200
    assert boto3.client("ec2").get_ebs_encryption_by_default()["EbsEncryptionByDefault"] is True


def test_password_policy(moto_aws, tmp_path) -> None:
    assert post(make_runtime(tmp_path), "password_policy").status == 200
    pp = boto3.client("iam").get_account_password_policy()["PasswordPolicy"]
    assert pp["MinimumPasswordLength"] == 14 and pp["MaxPasswordAge"] == 90


def test_access_analyzer_create_then_existing(tmp_path) -> None:
    aa = MagicMock()
    aa.list_analyzers.side_effect = [{"analyzers": []}, {"analyzers": [{"name": "mdr-access-analyzer"}]}]
    rt = make_runtime(tmp_path, aws=FakeFactory(accessanalyzer=aa))
    assert post(rt, "access_analyzer").body["message"] == "IAM Access Analyzer 已创建"
    assert post(rt, "access_analyzer").body["message"] == "Access Analyzer 已存在（mdr-access-analyzer）"
    aa.create_analyzer.assert_called_once()


def test_failure_is_envelope_without_exception_text(tmp_path) -> None:
    from botocore.exceptions import ClientError

    ec2 = MagicMock()
    ec2.enable_ebs_encryption_by_default.side_effect = ClientError(
        {"Error": {"Code": "UnauthorizedOperation", "Message": "secret details"}}, "EnableEbsEncryptionByDefault")
    resp = post(make_runtime(tmp_path, aws=FakeFactory(ec2=ec2)), "ebs_encryption")
    assert resp.status == 502 and resp.body["details"]["component"] == "ebs_encryption"
    assert "secret details" not in str(resp.body)


@pytest.mark.parametrize("item", ["disable_guardduty", ""])
def test_unknown_item_rejected(tmp_path, item) -> None:
    assert post(make_runtime(tmp_path, aws=FakeFactory()), item).status == 400


def test_uses_latest_deployment_region(tmp_path) -> None:
    ec2 = MagicMock()
    f = FakeFactory(ec2=ec2)
    rt = make_runtime(tmp_path, aws=f)
    rt.repo.update_phase("deploy-123456789012-eu-west-1", "p1", "done")
    post(rt, "ebs_encryption")
    assert f.requests == [("ec2", "eu-west-1", True)]
