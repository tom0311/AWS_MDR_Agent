"""P1/P3 CloudFormation deployment (task 6.6; Requirements 2.1, 2.6, 14.3)."""

from __future__ import annotations

from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError

from mdr_core.errors import CALL_ORIGIN_ATTR, CallOrigin
from mdr_core.services import deploy

from .svc_helpers import DEP, FakeFactory, call, make_runtime

H = {"deploy_phase": deploy.deploy_phase}


def test_p3_creates_stack_with_params(moto_aws, tmp_path) -> None:
    rt = make_runtime(tmp_path)
    resp = call(rt, H, "POST", "/deploy/p3", {"deploymentId": DEP, "params": {"email": "a@example.com"}})
    assert resp.status == 200, resp.body
    assert resp.body == {"phase": "p3", "status": "done", "stackName": "mdr-routing"}
    stack = boto3.client("cloudformation").describe_stacks(StackName="mdr-routing")["Stacks"][0]
    assert stack["StackStatus"] == "CREATE_COMPLETE"
    assert {"ParameterKey": "NotificationEmail", "ParameterValue": "a@example.com"} in stack["Parameters"]
    assert {"Key": "DeploymentId", "Value": DEP} in stack["Tags"]
    assert rt.repo.list_phase_statuses(DEP)["p3"] == "done"


def test_existing_complete_stack_is_skipped(moto_aws, tmp_path) -> None:
    rt = make_runtime(tmp_path)
    call(rt, H, "POST", "/deploy/p3", {"deploymentId": DEP, "params": {"email": ""}})
    resp = call(rt, H, "POST", "/deploy/p3", {"deploymentId": DEP})
    assert resp.status == 200 and resp.body["skipped"] is True


def _fake_cfn(statuses: list[str | None]):
    cfn = MagicMock()
    seq = iter(statuses)

    def describe(StackName):
        s = next(seq)
        if s is None:
            raise ClientError({"Error": {"Code": "ValidationError", "Message": f"Stack with id {StackName} does not exist"}},
                              "DescribeStacks")
        return {"Stacks": [{"StackId": "id", "StackStatus": s}]}

    cfn.describe_stacks.side_effect = describe
    return cfn


def test_in_progress_waits_instead_of_creating(tmp_path) -> None:
    cfn = _fake_cfn(["CREATE_IN_PROGRESS", "CREATE_IN_PROGRESS", "CREATE_COMPLETE"])
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn))
    resp = call(rt, H, "POST", "/deploy/p3", {"deploymentId": DEP})
    assert resp.status == 200 and resp.body.get("resumed") is True
    cfn.create_stack.assert_not_called()


def test_rollback_complete_is_recreated(tmp_path) -> None:
    cfn = _fake_cfn(["ROLLBACK_COMPLETE"])
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn))
    assert call(rt, H, "POST", "/deploy/p3", {"deploymentId": DEP}).status == 200
    cfn.delete_stack.assert_called_once_with(StackName="mdr-routing")
    names = [c.args[0] for c in cfn.get_waiter.call_args_list]
    assert names == ["stack_delete_complete", "stack_create_complete"]
    assert cfn.create_stack.call_args.kwargs["StackName"] == "mdr-routing"


def test_failure_marks_phase_failed_and_returns_envelope(tmp_path) -> None:
    cfn = _fake_cfn([None])
    err = ClientError({"Error": {"Code": "InsufficientCapabilitiesException", "Message": "secret AKIAIOSFODNN7EXAMPLE"}},
                      "CreateStack")
    setattr(err, CALL_ORIGIN_ATTR, CallOrigin("cloudformation:CreateStack", True))
    cfn.create_stack.side_effect = err
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn))
    resp = call(rt, H, "POST", "/deploy/p3", {"deploymentId": DEP})
    assert resp.status == 502 and resp.body["code"] == "AWS_CALL_FAILED"
    assert resp.body["details"] == {"phase": "p3", "stackName": "mdr-routing",
                                    "awsErrorCode": "InsufficientCapabilitiesException"}
    assert "AKIA" not in str(resp.body)
    assert rt.repo.list_phase_statuses(DEP)["p3"] == "failed"


def test_target_account_denied_is_classified(tmp_path) -> None:
    cfn = MagicMock()
    err = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "DescribeStacks")
    setattr(err, CALL_ORIGIN_ATTR, CallOrigin("cloudformation:DescribeStacks", True))
    cfn.describe_stacks.side_effect = err
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn))
    resp = call(rt, H, "POST", "/deploy/p1", {"deploymentId": DEP})
    assert resp.status == 403 and resp.body["code"] == "TARGET_ACCOUNT_ACCESS_FAILED"


def test_p1_runs_flow_logs_after_skip(tmp_path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(deploy, "ensure_vpc_flow_logs", lambda aws, region: calls.append(region) or {})
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=_fake_cfn(["UPDATE_COMPLETE"])))
    assert call(rt, H, "POST", "/deploy/p1", {"deploymentId": DEP}).body["skipped"] is True
    assert calls == ["us-east-1"]


def test_p1_runs_flow_logs_after_create(tmp_path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(deploy, "ensure_vpc_flow_logs", lambda aws, region: calls.append(region) or {})
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=_fake_cfn([None])))
    assert call(rt, H, "POST", "/deploy/p1", {"deploymentId": "deploy-123456789012-eu-west-1"}).status == 200
    assert calls == ["eu-west-1"]
    assert "TemplateBody" in rt.aws.clients["cloudformation"].create_stack.call_args.kwargs


def test_clients_use_deployment_region_and_target_account(tmp_path) -> None:
    f = FakeFactory(cloudformation=_fake_cfn(["CREATE_COMPLETE"]))
    rt = make_runtime(tmp_path, aws=f)
    call(rt, H, "POST", "/deploy/p3", {"deploymentId": "deploy-123456789012-ap-southeast-1"})
    assert f.requests == [("cloudformation", "ap-southeast-1", True)]


@pytest.mark.parametrize("dep,region", [(DEP, "us-east-1"), ("deploy-123456789012-us-gov-west-1", "us-gov-west-1"),
                                        ("bad", None)])
def test_region_of(dep, region) -> None:
    assert deploy.region_of(dep) == region
