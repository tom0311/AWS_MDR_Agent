"""P1–P3 checks (task 7.2; Requirements 2.1, 6.3). moto plus stubs where moto is limited."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError

from mdr_core.services import checks

from .svc_helpers import call, make_runtime

H = {"check_p1": checks.check_p1, "check_p2": checks.check_p2, "check_p3": checks.check_p3}
P1_KEYS = {"rootMfa", "iamAdmin", "cloudtrail", "config", "vpc_flow_logs", "budgets", "s3PublicBlock",
           "ebsEncryption", "passwordPolicy", "supportPlan", "allReady"}


@pytest.fixture
def moto_with_managed_policies(monkeypatch):
    from moto import mock_aws

    for k, v in {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
                 "AWS_SESSION_TOKEN": "testing", "MOTO_IAM_LOAD_MANAGED_POLICIES": "true"}.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


def test_p1_shape_and_admin_detection(moto_with_managed_policies, tmp_path) -> None:
    iam = boto3.client("iam")
    iam.create_user(UserName="alice")
    iam.attach_user_policy(UserName="alice", PolicyArn=checks.ADMIN_POLICY)
    iam.create_user(UserName="bob")
    iam.create_group(GroupName="admins")
    iam.attach_group_policy(GroupName="admins", PolicyArn=checks.ADMIN_POLICY)
    iam.add_user_to_group(GroupName="admins", UserName="bob")
    iam.create_user(UserName="carol")
    boto3.client("ec2").enable_ebs_encryption_by_default()

    body = call(make_runtime(tmp_path), H, "GET", "/check/p1").body
    assert set(body) == P1_KEYS
    assert sorted(body["iamAdmin"]["users"]) == ["alice", "bob"] and body["iamAdmin"]["found"] is True
    assert body["ebsEncryption"] == {"enabled": True, "detail": "已启用"}
    assert body["vpc_flow_logs"]["coverage"]["total"] >= 1  # moto default VPC
    assert body["allReady"] is False


def test_p1_failed_subcheck_has_code_not_message(tmp_path) -> None:
    class Denied:
        def __getattr__(self, name):
            def fail(*a, **k):
                raise ClientError({"Error": {"Code": "AccessDenied", "Message": "secret internals"}}, name)
            return fail

    rt = make_runtime(tmp_path)
    rt.aws = MagicMock()
    rt.aws.client.return_value = Denied()
    body = call(rt, H, "GET", "/check/p1").body
    dumped = json.dumps(body, ensure_ascii=False)
    assert "secret internals" not in dumped
    assert body["rootMfa"]["detail"] == "检查失败（AccessDenied）"
    assert body["allReady"] is False


def test_p2_guardduty_and_securityhub(tmp_path) -> None:
    gd, sh, aa = MagicMock(), MagicMock(), MagicMock()
    gd.list_detectors.return_value = {"DetectorIds": ["d1"]}
    gd.get_detector.return_value = {"Status": "ENABLED", "FindingPublishingFrequency": "FIFTEEN_MINUTES"}
    sh.get_enabled_standards.return_value = {"StandardsSubscriptions": [
        {"StandardsArn": "arn:aws:securityhub:us-east-1::standards/aws-foundational-security-best-practices/v/1.0.0"},
        {"StandardsArn": "arn:aws:securityhub:us-east-1::standards/cis-aws-foundations-benchmark/v/1.4.0"}]}
    aa.list_analyzers.return_value = {"analyzers": []}
    from .svc_helpers import FakeFactory

    body = call(make_runtime(tmp_path, aws=FakeFactory(guardduty=gd, securityhub=sh, accessanalyzer=aa)), H, "GET",
                "/check/p2").body
    assert body["standards"] == {"FSBP": True, "CIS": True, "PCI_DSS": False}
    assert body["allReady"] is True and body["accessAnalyzer"] == {"enabled": False, "detail": "未启用"}


def test_p2_security_hub_not_enabled(tmp_path) -> None:
    from .svc_helpers import FakeFactory

    gd, sh, aa = MagicMock(), MagicMock(), MagicMock()
    gd.list_detectors.return_value = {"DetectorIds": []}
    sh.describe_hub.side_effect = ClientError({"Error": {"Code": "InvalidAccessException", "Message": "x"}}, "DescribeHub")
    aa.list_analyzers.return_value = {"analyzers": [{"name": "a"}]}
    body = call(make_runtime(tmp_path, aws=FakeFactory(guardduty=gd, securityhub=sh, accessanalyzer=aa)), H, "GET",
                "/check/p2").body
    assert body["securityhub"] == {"enabled": False, "detail": "未启用"}
    assert body["guardduty"]["detail"] == "未启用" and body["allReady"] is False


def test_p3_topic_rules_subscriptions(moto_aws, tmp_path) -> None:
    sns, events = boto3.client("sns"), boto3.client("events")
    boto3.client("sns").create_topic(Name="mdr-security-alerts-old")  # must not match
    arn = sns.create_topic(Name="mdr-security-alerts")["TopicArn"]
    sns.subscribe(TopicArn=arn, Protocol="email", Endpoint="a@example.com")
    events.put_rule(Name="mdr-high-severity-findings", EventPattern=json.dumps({"source": ["aws.securityhub"]}))
    body = call(make_runtime(tmp_path), H, "GET", "/check/p3").body
    assert body["snsTopic"]["arn"] == arn
    assert body["subscriptions"]["count"] == 1
    assert body["highSeverityRule"]["exists"] is True
    assert body["mediumSeverityRule"] == {"exists": False, "state": "", "detail": "未创建"}
    assert body["allReady"] is False


def test_p3_no_topic(moto_aws, tmp_path) -> None:
    body = call(make_runtime(tmp_path), H, "GET", "/check/p3").body
    assert body["snsTopic"] == {"exists": False, "arn": "", "detail": "未创建"}
    assert body["subscriptions"]["detail"] == "Topic 未创建"
