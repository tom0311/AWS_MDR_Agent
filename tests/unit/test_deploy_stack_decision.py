"""Unit tests for mdr_core.orchestration.stack_ops (task 6.4; Requirements 2.5, 14.3)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from mdr_core.orchestration import stack_ops as so

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("status,action", [
    ("CREATE_COMPLETE", "skip"), ("UPDATE_COMPLETE", "skip"),
    ("CREATE_IN_PROGRESS", "wait"), ("UPDATE_IN_PROGRESS", "wait"), ("DELETE_IN_PROGRESS", "wait"),
    ("UPDATE_COMPLETE_CLEANUP_IN_PROGRESS", "wait"), ("ROLLBACK_IN_PROGRESS", "wait"),
    ("ROLLBACK_COMPLETE", "recreate"), ("DELETE_COMPLETE", "recreate"),
    (None, "create"), ("", "create"), ("CREATE_FAILED", "create"), ("UPDATE_ROLLBACK_COMPLETE", "create"),
])
def test_decide_stack_action(status, action) -> None:
    assert so.decide_stack_action(status) == action


def test_asr_constants() -> None:
    assert so.ASR_STACK_NAME == "mdr-asr-orchestrator"
    assert so.ASR_TEMPLATE_URL.endswith("/automated-security-response-on-aws/latest/aws-sharr-deploy.template")
    assert {p["ParameterKey"] for p in so.ASR_PARAMETERS} == {
        "LoadSCAdminStack", "TicketGenFunctionName", "ReuseOrchestratorLogGroup", "UseCloudWatchMetrics",
        "UseCloudWatchMetricsAlarms"}


def test_only_p1_p3_are_cfn_phases() -> None:
    assert set(so.PHASE_STACKS) == {"p1", "p3"}
    names = {s.stack_name for s in so.PHASE_STACKS.values()}
    assert "mdr-detection" not in names and "mdr-response" not in names


def test_build_cfn_params() -> None:
    assert so.build_cfn_params("p3", {"email": "a@example.com"}) == [
        {"ParameterKey": "NotificationEmail", "ParameterValue": "a@example.com"}]
    assert so.build_cfn_params("p3", {"email": "", "fsbp": "true"}) == [
        {"ParameterKey": "NotificationEmail", "ParameterValue": ""}]
    assert so.build_cfn_params("p1", None) == []
    assert so.build_cfn_params("p2", {"fsbp": "true"}) == []
    assert so.build_cfn_params("p1", {"ArbitraryParam": "x"}) == []


def test_template_sources() -> None:
    local = so.LocalFileTemplateSource(ROOT).template_args("p1")
    assert "AWS::CloudTrail::Trail" in local["TemplateBody"]
    assert so.S3TemplateSource("tpl-bucket").template_args("p3") == {
        "TemplateURL": "https://tpl-bucket.s3.amazonaws.com/templates/phase3-routing.yaml"}
    with pytest.raises(KeyError):
        so.S3TemplateSource("b").template_args("p2")


def test_stack_tags() -> None:
    tags = so.stack_tags("p4", "deploy-x", {"Solution": "AWS-ASR-Official"})
    assert {"Key": "Solution", "Value": "AWS-ASR-Official"} in tags and len(tags) == 4


def test_get_stack_status() -> None:
    cfn = MagicMock()
    cfn.describe_stacks.return_value = {"Stacks": [{"StackId": "id", "StackStatus": "ROLLBACK_COMPLETE",
                                                    "StackStatusReason": "key AKIAIOSFODNN7EXAMPLE bad"}]}
    st = so.get_stack_status(cfn, "mdr-foundation")
    assert st["status"] == "ROLLBACK_COMPLETE" and "AKIA" not in st["reason"]
    cfn.describe_stacks.side_effect = ClientError(
        {"Error": {"Code": "ValidationError", "Message": "Stack with id x does not exist"}}, "DescribeStacks")
    assert so.get_stack_status(cfn, "x") is None
    cfn.describe_stacks.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "DescribeStacks")
    with pytest.raises(ClientError):
        so.get_stack_status(cfn, "x")


def test_failure_reason_redacted() -> None:
    cfn = MagicMock()
    cfn.describe_stack_events.return_value = {"StackEvents": [
        {"ResourceStatus": "ROLLBACK_IN_PROGRESS", "ResourceStatusReason": "rolling back"},
        {"LogicalResourceId": "Trail", "ResourceStatus": "CREATE_FAILED",
         "ResourceStatusReason": "secret=abcdefgh12345678 denied"},
        {"LogicalResourceId": "Bucket", "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "first failure"},
    ]}
    assert so.failure_reason(cfn, "s") == "Bucket: first failure"
    cfn.describe_stack_events.side_effect = RuntimeError("x")
    assert so.failure_reason(cfn, "s") == ""
