"""P4 official ASR deployment (task 6.10; Requirements 2.1, 2.5)."""

from __future__ import annotations

from unittest.mock import MagicMock

from botocore.exceptions import ClientError

from mdr_core.orchestration.stack_ops import ASR_TEMPLATE_URL
from mdr_core.services import deploy

from .svc_helpers import DEP, FakeFactory, call, make_runtime

H = {"deploy_phase": deploy.deploy_phase}


def fake_cfn(status: str | None):
    cfn = MagicMock()
    if status is None:
        cfn.describe_stacks.side_effect = ClientError(
            {"Error": {"Code": "ValidationError", "Message": "Stack with id mdr-asr-orchestrator does not exist"}},
            "DescribeStacks")
    else:
        cfn.describe_stacks.return_value = {"Stacks": [{"StackId": "id", "StackStatus": status}]}
    return cfn


def fake_logs(names=()):
    logs = MagicMock()
    logs.describe_log_groups.side_effect = lambda logGroupNamePrefix: {
        "logGroups": [{"logGroupName": n} for n in names if n.startswith(logGroupNamePrefix)]}
    return logs


def run(tmp_path, cfn, logs=None, background=None, params=None):
    rt = make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn, logs=logs or fake_logs()), background=background)
    return rt, call(rt, H, "POST", "/deploy/p4", {"deploymentId": DEP, "params": params or {}})


def test_create_uses_fixed_name_url_and_params(tmp_path) -> None:
    cfn = fake_cfn(None)
    rt, resp = run(tmp_path, cfn)
    assert resp.status == 200 and resp.body == {"phase": "p4", "status": "done", "stackName": "mdr-asr-orchestrator"}
    kw = cfn.create_stack.call_args.kwargs
    assert kw["StackName"] == "mdr-asr-orchestrator" and kw["TemplateURL"] == ASR_TEMPLATE_URL
    assert kw["Capabilities"] == ["CAPABILITY_NAMED_IAM", "CAPABILITY_AUTO_EXPAND"]
    assert {"ParameterKey": "LoadSCAdminStack", "ParameterValue": "yes"} in kw["Parameters"]
    assert {"Key": "Solution", "Value": "AWS-ASR-Official"} in kw["Tags"]
    cfn.get_waiter.assert_called_with("stack_create_complete")
    assert cfn.get_waiter.return_value.wait.call_args.kwargs["WaiterConfig"] == {"Delay": 15, "MaxAttempts": 90}
    assert rt.repo.list_phase_statuses(DEP)["p4"] == "done"


def test_params_cannot_change_stack(tmp_path) -> None:
    cfn = fake_cfn(None)
    run(tmp_path, cfn, params={"playbooks": "s3_block", "auto_mode": "auto"})
    kw = cfn.create_stack.call_args.kwargs
    assert kw["StackName"] == "mdr-asr-orchestrator" and kw["TemplateURL"] == ASR_TEMPLATE_URL


def test_existing_complete_is_skipped(tmp_path) -> None:
    cfn = fake_cfn("CREATE_COMPLETE")
    _, resp = run(tmp_path, cfn)
    assert resp.body["skipped"] is True
    cfn.create_stack.assert_not_called()


def test_in_progress_is_resumed(tmp_path) -> None:
    cfn = fake_cfn("CREATE_IN_PROGRESS")
    _, resp = run(tmp_path, cfn)
    assert resp.body["resumed"] is True
    cfn.create_stack.assert_not_called()


def test_rollback_complete_is_recreated(tmp_path) -> None:
    cfn = fake_cfn("ROLLBACK_COMPLETE")
    run(tmp_path, cfn)
    cfn.delete_stack.assert_called_once_with(StackName="mdr-asr-orchestrator")
    cfn.create_stack.assert_called_once()


def test_residual_asr_log_groups_removed_first(tmp_path) -> None:
    logs = fake_logs(["SO0111-SHARR-Orchestrator", "/aws/lambda/SO0111-x", "/mdr/vpc-flow-logs"])
    run(tmp_path, fake_cfn(None), logs=logs)
    deleted = [c.kwargs["logGroupName"] for c in logs.delete_log_group.call_args_list]
    assert deleted == ["SO0111-SHARR-Orchestrator", "/aws/lambda/SO0111-x"]


def test_failure_marks_failed(tmp_path) -> None:
    cfn = fake_cfn(None)
    cfn.get_waiter.return_value.wait.side_effect = RuntimeError("Waiter StackCreateComplete failed")
    rt, resp = run(tmp_path, cfn)
    assert resp.status == 502 and resp.body["details"]["stackName"] == "mdr-asr-orchestrator"
    assert rt.repo.list_phase_statuses(DEP)["p4"] == "failed"


def test_background_mode_returns_202_and_runs_later(tmp_path) -> None:
    jobs = []
    cfn = fake_cfn(None)
    rt, resp = run(tmp_path, cfn, background=lambda fn, *args: jobs.append((fn, args)))
    assert resp.status == 202 and resp.body["status"] == "running"
    assert rt.repo.list_phase_statuses(DEP)["p4"] == "running"
    cfn.create_stack.assert_not_called()
    fn, args = jobs[0]
    fn(*args)
    assert rt.repo.list_phase_statuses(DEP)["p4"] == "done"


def test_background_failure_is_recorded(tmp_path) -> None:
    jobs = []
    cfn = fake_cfn(None)
    cfn.create_stack.side_effect = RuntimeError("boom")
    rt, _ = run(tmp_path, cfn, background=lambda fn, *args: jobs.append((fn, args)))
    fn, args = jobs[0]
    fn(*args)  # must not raise
    assert rt.repo.list_phase_statuses(DEP)["p4"] == "failed"
