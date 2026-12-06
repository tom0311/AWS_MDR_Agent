"""Destructive cleanup tools (task 13.10; conflict C5)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import boto3
from botocore.exceptions import ClientError

from mdr_core.services.cleanup import CLEANUP_STACKS

from tests.unit.svc_helpers import make_runtime

from .tool_helpers import ALLOW, DEP, DST, call, tool_runtime

EMPTY_TEMPLATE = json.dumps({"Resources": {"T": {"Type": "AWS::SNS::Topic"}}})
ROOT = Path(__file__).resolve().parents[2]


def stack_cfn(status):
    cfn = MagicMock()
    cfn.describe_stacks.return_value = {"Stacks": [{"StackName": "s", "StackStatus": status}]}
    return cfn


STACKS_MANIFEST = sorted(({"type": "cloudformation_stack", "id": n} for n in CLEANUP_STACKS), key=lambda e: e["id"])


def test_cleanup_deletes_only_the_approved_manifest_and_verifies(moto_aws, tmp_path) -> None:
    cfn = boto3.client("cloudformation")
    for name in (*CLEANUP_STACKS, "unrelated-stack"):
        cfn.create_stack(StackName=name, TemplateBody=EMPTY_TEMPLATE)
    manifest = [e for e in STACKS_MANIFEST if e["id"] != "mdr-routing"]  # approved without mdr-routing
    res = call("cleanup_mdr_resources", {**DST, "manifest": manifest}, make_runtime(tmp_path), approvals=ALLOW)
    assert res["ok"] is True, res
    out = res["result"]
    assert out["status"] == "COMPLETED" and out["remaining"] == [], out
    assert {v["id"]: v["result"] for v in out["verifications"]} == {e["id"]: "deleted" for e in manifest}
    live = {s["StackName"] for s in cfn.list_stacks()["StackSummaries"] if s["StackStatus"] != "DELETE_COMPLETE"}
    assert live == {"unrelated-stack", "mdr-routing"}


def test_cleanup_rejects_caller_supplied_stack_names(tmp_path) -> None:
    res = call("cleanup_mdr_resources", {**DST, "stacks": ["unrelated-stack"]}, tool_runtime(tmp_path),
               approvals=ALLOW)
    assert res["ok"] is False and res["error"]["code"] == "VALIDATION_FAILED"


def test_cleanup_rejects_manifest_outside_allowed_scope(tmp_path) -> None:
    for bad in ([{"type": "cloudformation_stack", "id": "unrelated-stack"}],
                [{"type": "s3_bucket", "id": "customer-data"}],
                [{"type": "log_group", "id": "/aws/lambda/customer"}],
                list(reversed(STACKS_MANIFEST))):  # not canonical order
        res = call("cleanup_mdr_resources", {**DST, "manifest": bad}, tool_runtime(tmp_path), approvals=ALLOW)
        assert res["ok"] is False and res["error"]["code"] == "VALIDATION_FAILED", bad


def test_delete_failed_stack_refuses_healthy_stack(tmp_path) -> None:
    cfn = stack_cfn("CREATE_COMPLETE")
    res = call("delete_failed_stack", {**DST, "stackName": "mdr-routing"}, tool_runtime(tmp_path, cloudformation=cfn),
               approvals=ALLOW)
    assert res["ok"] is False and res["error"]["code"] == "CONFLICT"
    cfn.delete_stack.assert_not_called()


def test_delete_failed_stack_missing_is_not_found(tmp_path) -> None:
    cfn = MagicMock()
    cfn.describe_stacks.side_effect = ClientError(
        {"Error": {"Code": "ValidationError", "Message": "Stack with id s does not exist"}}, "DescribeStacks")
    res = call("delete_failed_stack", {**DST, "stackName": "mdr-routing"}, tool_runtime(tmp_path, cloudformation=cfn),
               approvals=ALLOW)
    assert res["ok"] is False and res["error"]["code"] == "NOT_FOUND"
    cfn.delete_stack.assert_not_called()


def test_delete_failed_stack_deletes_rollback_complete(tmp_path) -> None:
    cfn = stack_cfn("ROLLBACK_COMPLETE")
    res = call("delete_failed_stack", {**DST, "stackName": "mdr-routing"}, tool_runtime(tmp_path, cloudformation=cfn),
               approvals=ALLOW)
    assert res["ok"] is True, res
    assert res["result"] == {"stack": "mdr-routing", "status": "deleted"}
    cfn.delete_stack.assert_called_once_with(StackName="mdr-routing")


def test_reset_deployment_state(tmp_path) -> None:
    rt = tool_runtime(tmp_path)
    rt.repo.update_phase(DEP, "p1", "done")
    res = call("reset_deployment_state", dict(DST), rt, approvals=ALLOW)
    assert res["ok"] is True, res
    assert set(res["result"]["phases"].values()) == {"pending"}
    assert set(rt.repo.get_deployment(DEP)["phases"].values()) == {"pending"}


def test_reset_deployment_state_without_record(tmp_path) -> None:
    res = call("reset_deployment_state", dict(DST), tool_runtime(tmp_path), approvals=ALLOW)
    assert res["ok"] is False and res["error"]["code"] == "NOT_FOUND"


def test_enable_automatic_remediation_disabled(tmp_path) -> None:
    res = call("enable_automatic_remediation", {**DST, "mode": "auto"}, tool_runtime(tmp_path), approvals=ALLOW)
    assert res["ok"] is False and res["error"]["code"] == "OPERATION_DISABLED"


def test_legacy_cleanup_script_uses_shared_stack_list() -> None:
    src = (ROOT / "cleanup.py").read_text(encoding="utf-8")
    assert "mdr-response" not in src and "mdr-detection" not in src
    assert "from mdr_core.services.cleanup import CLEANUP_STACKS" in src
    assert "for name in CLEANUP_STACKS" in src
