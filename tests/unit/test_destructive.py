"""Phase 5 cleanup: manifest, estimate, execution, live verification, status gate (tasks 22.1, 22.4, 22.5)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError

from mdr_core.errors import ValidationError
from mdr_core.services import destructive as d
from tests.unit.svc_helpers import make_runtime

EMPTY_TEMPLATE = json.dumps({"Resources": {"T": {"Type": "AWS::SNS::Topic"}}})
BUCKET_TEMPLATE = json.dumps({"Resources": {"B": {"Type": "AWS::S3::Bucket",
                                                  "Properties": {"BucketName": "mdr-foundation-logs-1"}}}})
DEP = "deploy-123456789012-us-east-1"


def stack(name):
    return {"type": d.STACK, "id": name}


# ── manifest ────────────────────────────────────────────────────────────────

def test_canonical_manifest_sorts_and_validates():
    m = d.canonical_manifest([stack("mdr-routing"), {"type": d.BUCKET, "id": "mdr-a1"}, stack("mdr-foundation"),
                              {"type": d.LOG_GROUP, "id": "/aws/lambda/SO0111-x"}])
    assert [d.entry_key(e) for e in m] == sorted(d.entry_key(e) for e in m)


@pytest.mark.parametrize("bad", [
    [], [stack("other")], [{"type": d.BUCKET, "id": "customer-data"}], [{"type": d.LOG_GROUP, "id": "/aws/x"}],
    [{"type": "iam_role", "id": "mdr-x"}], [stack("mdr-routing"), stack("mdr-routing")],
    [{"type": d.STACK, "id": "mdr-routing", "extra": 1}], [stack("mdr-routing")] * 0 + ["x"],
])
def test_canonical_manifest_rejects(bad):
    with pytest.raises(ValidationError):
        d.canonical_manifest(bad)


def test_require_canonical_rejects_unsorted():
    with pytest.raises(ValidationError):
        d.require_canonical([stack("mdr-routing"), stack("mdr-foundation")])
    assert d.require_canonical([stack("mdr-foundation"), stack("mdr-routing")])


# ── estimate ────────────────────────────────────────────────────────────────

def test_estimate_lists_existing_stacks_buckets_and_asr_log_groups(moto_aws, tmp_path):
    cfn = boto3.client("cloudformation")
    cfn.create_stack(StackName="mdr-foundation", TemplateBody=BUCKET_TEMPLATE)
    cfn.create_stack(StackName="mdr-routing", TemplateBody=EMPTY_TEMPLATE)
    cfn.create_stack(StackName="unrelated", TemplateBody=EMPTY_TEMPLATE)
    boto3.client("logs").create_log_group(logGroupName="SO0111-SHARR-x")
    boto3.client("logs").create_log_group(logGroupName="/aws/lambda/customer")
    rt = make_runtime(tmp_path)
    with_buckets = d.estimate(rt.aws, "us-east-1", empty_buckets=True)
    keys = [d.entry_key(e) for e in with_buckets["manifest"]]
    assert keys == sorted(keys)
    assert set(keys) == {(d.BUCKET, "mdr-foundation-logs-1"), (d.STACK, "mdr-foundation"), (d.STACK, "mdr-routing"),
                         (d.LOG_GROUP, "SO0111-SHARR-x")}
    assert all(i["impact"] for i in with_buckets["impacts"]) and with_buckets["warning"] is None
    without = d.estimate(rt.aws, "us-east-1", empty_buckets=False)
    assert (d.BUCKET, "mdr-foundation-logs-1") not in {d.entry_key(e) for e in without["manifest"]}
    assert without["warning"]


# ── status gate (Property 27 examples; property test in tests/property) ────────

M = [stack("mdr-foundation"), stack("mdr-routing")]
K1, K2 = d.entry_key(M[0]), d.entry_key(M[1])


@pytest.mark.parametrize("current,verifications,attempts,expected", [
    ("RUNNING", None, 0, "RUNNING"),
    ("RUNNING", {}, 0, "VERIFYING"),
    ("VERIFYING", {K1: "deleted", K2: "not_found"}, 1, "COMPLETED"),
    ("VERIFYING", {K1: "deleted", K2: "remaining"}, 1, "COMPLETED"),
    ("VERIFYING", {K1: "deleted", K2: "unverified"}, 1, "VERIFYING"),
    ("VERIFYING", {K1: "deleted"}, 1, "VERIFYING"),
    ("VERIFYING", {K1: "deleted", K2: "unverified"}, 3, "FAILED"),
    ("VERIFYING", {K1: "deleted", K2: "deleted", ("x", "y"): "deleted"}, 1, "VERIFYING"),
    ("COMPLETED", {}, 0, "COMPLETED"), ("FAILED", None, 0, "FAILED"),
])
def test_next_destructive_status(current, verifications, attempts, expected):
    assert d.next_destructive_status(current, verifications, M, attempts=attempts) == expected


def test_remaining_has_manual_steps_and_unverified_counts_as_remaining():
    rem = d.remaining_entries(M, {K1: "remaining", K2: "unverified"}, {K1: "删除失败：DELETE_FAILED"})
    assert [r["id"] for r in rem] == ["mdr-foundation", "mdr-routing"]
    assert rem[0]["reason"] == "删除失败：DELETE_FAILED" and all(r["manualSteps"] for r in rem)
    assert d.remaining_entries(M, {K1: "deleted", K2: "not_found"}) == []


# ── execute ────────────────────────────────────────────────────────────────

def test_execute_completes_and_records_job(moto_aws, tmp_path):
    cfn = boto3.client("cloudformation")
    cfn.create_stack(StackName="mdr-foundation", TemplateBody=EMPTY_TEMPLATE)
    rt = make_runtime(tmp_path)
    manifest = d.canonical_manifest([stack("mdr-foundation"), stack("mdr-routing")])
    job = d.execute(rt, "us-east-1", DEP, manifest, "destructive-job-1", sleep=lambda s: None)
    assert job["status"] == "COMPLETED" and job["remaining"] == []
    assert {v["id"]: v["result"] for v in job["verifications"]} == {"mdr-foundation": "deleted",
                                                                     "mdr-routing": "not_found"}
    assert rt.repo.get_cleanup_job("destructive-job-1")["status"] == "COMPLETED"


def test_execute_is_idempotent_for_finished_job(moto_aws, tmp_path):
    rt = make_runtime(tmp_path)
    manifest = [stack("mdr-routing")]
    first = d.execute(rt, "us-east-1", DEP, manifest, "destructive-job-2", sleep=lambda s: None)
    rt.aws = MagicMock(side_effect=AssertionError("must not run again"))
    assert d.execute(rt, "us-east-1", DEP, manifest, "destructive-job-2")["status"] == first["status"]


def test_unverifiable_resource_retries_with_backoff_then_fails(tmp_path):
    cfn = MagicMock()
    cfn.describe_stacks.side_effect = ClientError({"Error": {"Code": "Throttling", "Message": "x"}}, "D")
    aws = MagicMock()
    aws.client.side_effect = lambda service, **kw: cfn
    rt = make_runtime(tmp_path, aws=aws)
    sleeps = []
    job = d.execute(rt, "us-east-1", DEP, [stack("mdr-routing")], "destructive-job-3", sleep=sleeps.append,
                    max_attempts=3)
    assert job["status"] == "FAILED" and sleeps == [2, 4]
    (rem,) = job["remaining"]
    assert rem["id"] == "mdr-routing" and rem["manualSteps"]


def test_stack_still_present_is_remaining_but_completed(tmp_path):
    cfn = MagicMock()
    cfn.describe_stacks.return_value = {"Stacks": [{"StackName": "mdr-routing", "StackStatus": "DELETE_FAILED"}]}
    cfn.get_waiter.return_value.wait.side_effect = RuntimeError("waiter failed")
    aws = MagicMock()
    aws.client.side_effect = lambda service, **kw: cfn
    rt = make_runtime(tmp_path, aws=aws)
    job = d.execute(rt, "us-east-1", DEP, [stack("mdr-routing")], "destructive-job-4", sleep=lambda s: None)
    assert job["status"] == "COMPLETED"
    (rem,) = job["remaining"]
    assert rem["reason"].startswith("删除失败") and rem["manualSteps"] == d.MANUAL_STEPS[d.STACK]


def test_covered_stacks_are_deleted_with_service_role(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEANUP_ROLE_ARN", "arn:aws:iam::123456789012:role/MDR-CleanupExecutionRole")
    cfn = MagicMock()
    cfn.describe_stacks.side_effect = [
        {"Stacks": [{"StackName": "x", "StackStatus": "CREATE_COMPLETE"}]},  # existed (routing)
        {"Stacks": [{"StackName": "x", "StackStatus": "CREATE_COMPLETE"}]},  # existed (asr)
        {"Stacks": [{"StackName": "x", "StackStatus": "CREATE_COMPLETE"}]},  # _delete_stack asr
        {"Stacks": [{"StackName": "x", "StackStatus": "CREATE_COMPLETE"}]},  # _delete_stack routing
    ] + [ClientError({"Error": {"Code": "ValidationError", "Message": "Stack with id x does not exist"}}, "D")] * 4
    aws = MagicMock()
    aws.client.side_effect = lambda service, **kw: cfn
    rt = make_runtime(tmp_path, aws=aws)
    d.execute(rt, "us-east-1", DEP, d.canonical_manifest([stack("mdr-routing"), stack("mdr-asr-orchestrator")]),
              "destructive-job-5", sleep=lambda s: None)
    calls = {c.kwargs["StackName"]: c.kwargs.get("RoleARN") for c in cfn.delete_stack.call_args_list}
    assert calls == {"mdr-asr-orchestrator": None,
                     "mdr-routing": "arn:aws:iam::123456789012:role/MDR-CleanupExecutionRole"}
