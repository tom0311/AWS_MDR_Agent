"""Unit tests for the Orchestrator Lambda (task 9.6).

Rewritten: state goes through the Repository (moto DynamoDB); CloudFormation through
moto or stubs.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError

from lambdas.orchestrator import handler
from mdr_core import runtime as runtime_mod
from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.config import Settings
from mdr_core.orchestration.stack_ops import ASR_TEMPLATE_URL, S3TemplateSource
from mdr_core.repositories.dynamodb import DynamoDBRepository
from mdr_core.runtime import Runtime
from tests.contract.repo_fixtures import create_table
from tests.unit.p2_stubs import StubGuardDuty, StubSecurityHub

DEP = "deploy-123456789012-us-east-1"


class Factory(AwsClientFactory):
    """Real (moto) clients unless a fake is registered for the service."""

    def __init__(self, **fakes):
        super().__init__()
        self.fakes = fakes

    def client(self, service, **kw):
        return self.fakes[service] if service in self.fakes else super().client(service, **kw)


@pytest.fixture
def rt(moto_aws):
    create_table()
    runtime = Runtime(settings=Settings.from_env({"LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb"}),
                      repo=DynamoDBRepository("MDR-DeploymentState", AwsClientFactory()), aws=Factory(),
                      templates=S3TemplateSource("tpl-bucket"))
    runtime_mod.set_runtime(runtime)
    yield runtime
    runtime_mod.set_runtime(None)


def fake_cfn(statuses):
    cfn = MagicMock()
    seq = iter(statuses)

    def describe(StackName):
        s = next(seq)
        if s is None:
            raise ClientError({"Error": {"Code": "ValidationError",
                                         "Message": f"Stack with id {StackName} does not exist"}}, "DescribeStacks")
        return {"Stacks": [{"StackId": f"arn:stack/{StackName}", "StackStatus": s, "StackStatusReason": ""}]}

    cfn.describe_stacks.side_effect = describe
    cfn.create_stack.return_value = {"StackId": "arn:stack/new"}
    cfn.describe_stack_events.return_value = {"StackEvents": [
        {"LogicalResourceId": "Trail", "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "bad bucket"}]}
    return cfn


def test_unknown_action(rt):
    with pytest.raises(ValueError):
        handler.lambda_handler({"action": "explode"}, None)


def test_p3_start_then_complete(rt):
    cfn = fake_cfn([None, "CREATE_IN_PROGRESS", "CREATE_COMPLETE"])
    rt.aws.fakes["cloudformation"] = cfn
    start = handler.lambda_handler({"action": "deploy", "phase": "p3", "deploymentId": DEP,
                                    "params": {"email": "a@example.com"}}, None)
    assert start == {"stackId": "arn:stack/new", "status": "IN_PROGRESS"}
    kw = cfn.create_stack.call_args.kwargs
    assert kw["TemplateURL"] == "https://tpl-bucket.s3.amazonaws.com/templates/phase3-routing.yaml"
    assert kw["Parameters"] == [{"ParameterKey": "NotificationEmail", "ParameterValue": "a@example.com"}]
    assert rt.repo.list_phase_statuses(DEP)["p3"] == "running"

    poll = {"action": "check_status", "phase": "p3", "deploymentId": DEP, "stackId": "arn:stack/new"}
    assert handler.lambda_handler(poll, None)["status"] == "IN_PROGRESS"
    assert handler.lambda_handler(poll, None)["status"] == "COMPLETE"
    assert rt.repo.list_phase_statuses(DEP)["p3"] == "done"


def test_existing_complete_is_skipped(rt):
    rt.aws.fakes["cloudformation"] = fake_cfn(["CREATE_COMPLETE", "CREATE_COMPLETE"])
    result = handler.lambda_handler({"action": "deploy", "phase": "p3", "deploymentId": DEP}, None)
    assert result["status"] == "COMPLETE" and result["skipped"] is True
    assert rt.repo.list_phase_statuses(DEP)["p3"] == "done"


def test_rollback_reports_failed_with_reason(rt):
    rt.aws.fakes["cloudformation"] = fake_cfn(["ROLLBACK_COMPLETE"])
    result = handler.lambda_handler({"action": "check_status", "phase": "p1", "deploymentId": DEP,
                                     "stackId": "mdr-foundation"}, None)
    assert result["status"] == "FAILED" and result["errorCode"] == "STACK_ROLLBACK_COMPLETE"
    assert result["reason"] == "Trail: bad bucket"
    assert rt.repo.list_phase_statuses(DEP)["p1"] == "failed"


def test_p1_complete_runs_flow_logs(rt, monkeypatch):
    calls = []
    from mdr_core.services import deploy

    monkeypatch.setattr(deploy, "ensure_vpc_flow_logs", lambda aws, region: calls.append(region))
    rt.aws.fakes["cloudformation"] = fake_cfn(["CREATE_COMPLETE"])
    handler.lambda_handler({"action": "check_status", "phase": "p1", "deploymentId": DEP}, None)
    assert calls == ["us-east-1"]


def test_p2_is_direct_and_complete(rt):
    rt.aws.fakes.update(guardduty=StubGuardDuty(), securityhub=StubSecurityHub())
    result = handler.lambda_handler({"action": "deploy", "phase": "p2", "deploymentId": DEP,
                                     "params": {"fsbp": "true"}}, None)
    assert result["status"] == "COMPLETE" and result["direct"] is True
    assert rt.repo.list_phase_statuses(DEP)["p2"] == "done"
    assert handler.lambda_handler({"action": "check_status", "phase": "p2", "deploymentId": DEP}, None) == \
        {"status": "COMPLETE"}


def test_p2_failure_is_failed_result(rt):
    rt.aws.fakes.update(guardduty=StubGuardDuty(fail="list_detectors"), securityhub=StubSecurityHub())
    result = handler.lambda_handler({"action": "deploy", "phase": "p2", "deploymentId": DEP}, None)
    assert result["status"] == "FAILED" and result["errorCode"] == "AWS_CALL_FAILED"
    assert rt.repo.list_phase_statuses(DEP)["p2"] == "failed"


def test_p4_uses_official_asr(rt):
    cfn = fake_cfn([None])
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    rt.aws.fakes.update(cloudformation=cfn, logs=logs)
    result = handler.lambda_handler({"action": "deploy", "phase": "p4", "deploymentId": DEP,
                                     "params": {"playbooks": "s3_block"}}, None)
    assert result["status"] == "IN_PROGRESS"
    kw = cfn.create_stack.call_args.kwargs
    assert kw["StackName"] == "mdr-asr-orchestrator" and kw["TemplateURL"] == ASR_TEMPLATE_URL


def test_stack_not_found_on_check(rt):
    rt.aws.fakes["cloudformation"] = fake_cfn([None])
    result = handler.lambda_handler({"action": "check_status", "phase": "p3", "deploymentId": DEP}, None)
    assert result["status"] == "FAILED" and result["errorCode"] == "NOT_FOUND"


def test_phase_state_written_when_record_has_no_phases(rt):
    # The legacy SET phases.#phase failed when the record had no phases map.
    boto3.resource("dynamodb").Table("MDR-DeploymentState").put_item(Item={"deploymentId": DEP})
    rt.aws.fakes["cloudformation"] = fake_cfn(["CREATE_COMPLETE"])
    handler.lambda_handler({"action": "check_status", "phase": "p3", "deploymentId": DEP}, None)
    assert rt.repo.list_phase_statuses(DEP) == {"p3": "done"}


def test_unknown_phase_fails(rt):
    result = handler.lambda_handler({"action": "deploy", "phase": "p9", "deploymentId": DEP}, None)
    assert result["status"] == "FAILED" and result["errorCode"] == "VALIDATION_FAILED"
    assert rt.repo.get_deployment(DEP) is None
