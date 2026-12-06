"""Cleanup service (task 7.5; Requirements 2.1, 3.5, 6.3). moto cloudformation/s3/logs."""

from __future__ import annotations

import json
from dataclasses import replace
from unittest.mock import MagicMock

import boto3
from botocore.exceptions import ClientError

from mdr_core.services import cleanup

from .svc_helpers import DEP, FakeFactory, call, make_runtime

H = {n: getattr(cleanup, n) for n in ("cleanup_preflight", "start_cleanup", "cleanup_status", "retry_cleanup")}

BUCKET_TEMPLATE = json.dumps({"Resources": {"B": {"Type": "AWS::S3::Bucket",
                                                  "Properties": {"BucketName": "mdr-cloudtrail-test"}}}})
EMPTY_TEMPLATE = json.dumps({"Resources": {"T": {"Type": "AWS::SNS::Topic"}}})


def enabled(rt):
    rt.settings = replace(rt.settings, enable_destructive_api=True)
    return rt


def test_disabled_by_default(tmp_path) -> None:
    rt = make_runtime(tmp_path, aws=FakeFactory())
    for path in ("/cleanup", "/cleanup/retry"):
        resp = call(rt, H, "POST", path, {})
        assert resp.status == 403 and resp.body["code"] == "OPERATION_DISABLED"
    assert rt.repo.get_cleanup_job() is None


def test_status_without_job(tmp_path) -> None:
    body = call(make_runtime(tmp_path, aws=FakeFactory()), H, "GET", "/cleanup/status").body
    assert body == {"inProgress": False, "done": False, "results": [], "progress": "0/0", "elapsedTotal": 0,
                    "success": None, "hasErrors": False}


def test_preflight_lists_non_empty_buckets(moto_aws, tmp_path) -> None:
    boto3.client("cloudformation").create_stack(StackName="mdr-foundation", TemplateBody=BUCKET_TEMPLATE)
    boto3.client("s3").put_object(Bucket="mdr-cloudtrail-test", Key="a", Body=b"x")
    body = call(make_runtime(tmp_path), H, "GET", "/cleanup/preflight").body
    assert body == {"hasBucketsWithData": True,
                    "buckets": [{"bucket": "mdr-cloudtrail-test", "stack": "mdr-foundation", "objectCount": 1}]}


def test_full_cleanup_with_buckets_and_reset(moto_aws, tmp_path) -> None:
    cfn = boto3.client("cloudformation")
    cfn.create_stack(StackName="mdr-foundation", TemplateBody=BUCKET_TEMPLATE)
    cfn.create_stack(StackName="mdr-routing", TemplateBody=EMPTY_TEMPLATE)
    cfn.create_stack(StackName="unrelated-stack", TemplateBody=EMPTY_TEMPLATE)
    boto3.client("s3").put_object(Bucket="mdr-cloudtrail-test", Key="a", Body=b"x")
    boto3.client("logs").create_log_group(logGroupName="SO0111-SHARR-Orchestrator")

    rt = enabled(make_runtime(tmp_path))
    rt.repo.update_phase(DEP, "p1", "done")
    resp = call(rt, H, "POST", "/cleanup", {"resetState": True, "emptyBuckets": False})
    assert resp.body == {"started": True, "message": "清理任务已启动"}

    status = call(rt, H, "GET", "/cleanup/status").body
    assert status["done"] is True and status["inProgress"] is False and status["success"] is True
    assert {r["stack"]: r["status"] for r in status["results"]} == {
        "mdr-asr-orchestrator": "not_found", "mdr-routing": "deleted", "mdr-foundation": "deleted",
        "MDR-CrossAccount-Role": "not_found"}
    assert status["progress"] == "4/4"
    assert rt.repo.get_deployment(DEP) is None
    remaining = {s["StackName"] for s in cfn.list_stacks()["StackSummaries"] if s["StackStatus"] != "DELETE_COMPLETE"}
    assert remaining == {"unrelated-stack"}
    assert boto3.client("logs").describe_log_groups(logGroupNamePrefix="SO0111")["logGroups"] == []


def test_conflict_when_in_progress(tmp_path) -> None:
    rt = enabled(make_runtime(tmp_path, aws=FakeFactory()))
    rt.repo.put_cleanup_job({"inProgress": True, "done": False, "results": []})
    for path in ("/cleanup", "/cleanup/retry"):
        resp = call(rt, H, "POST", path, {})
        assert resp.status == 409 and resp.body["code"] == "CONFLICT"


def _failing_cfn(code="AccessDenied"):
    cfn = MagicMock()
    cfn.list_stack_resources.return_value = {"StackResourceSummaries": []}
    cfn.describe_stacks.return_value = {"Stacks": [{"StackStatus": "CREATE_COMPLETE"}]}
    cfn.delete_stack.side_effect = ClientError({"Error": {"Code": code, "Message": "secret internals"}}, "DeleteStack")
    return cfn


def test_errors_recorded_with_code_then_retry(tmp_path) -> None:
    cfn = _failing_cfn()
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    rt = enabled(make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn, logs=logs)))
    call(rt, H, "POST", "/cleanup", {})
    status = call(rt, H, "GET", "/cleanup/status").body
    assert status["hasErrors"] is True and status["success"] is False
    assert all(r == {"stack": r["stack"], "status": "error", "errorCode": "AccessDenied"} for r in status["results"])
    assert "secret internals" not in json.dumps(status)

    cfn.delete_stack.side_effect = None
    resp = call(rt, H, "POST", "/cleanup/retry", {})
    assert resp.body == {"started": True, "message": "Retrying 4 failed stacks"}
    status = call(rt, H, "GET", "/cleanup/status").body
    assert status["success"] is True and {r["status"] for r in status["results"]} == {"deleted"}


def test_retry_with_nothing_failed(tmp_path) -> None:
    rt = enabled(make_runtime(tmp_path, aws=FakeFactory()))
    rt.repo.put_cleanup_job({"inProgress": False, "done": True, "results": [{"stack": "mdr-routing",
                                                                            "status": "deleted"}]})
    assert call(rt, H, "POST", "/cleanup/retry", None).body == {"started": False, "message": "No failed stacks to retry"}


def test_background_runner_used(tmp_path) -> None:
    jobs = []
    rt = enabled(make_runtime(tmp_path, aws=FakeFactory(), background=lambda fn, *a: jobs.append(fn)))
    call(rt, H, "POST", "/cleanup", {})
    assert jobs == [cleanup.cleanup_worker]
    assert call(rt, H, "GET", "/cleanup/status").body["inProgress"] is True


def test_worker_crash_does_not_leave_job_running(tmp_path) -> None:
    aws = MagicMock()
    aws.client.side_effect = RuntimeError("no network")
    rt = enabled(make_runtime(tmp_path, aws=aws))
    call(rt, H, "POST", "/cleanup", {})
    status = call(rt, H, "GET", "/cleanup/status").body
    assert status["inProgress"] is False and status["done"] is True and status["hasErrors"] is True


def test_empty_buckets_removes_stack_buckets_first(moto_aws, tmp_path) -> None:
    # moto cannot delete a stack whose bucket was removed out of band (real CloudFormation
    # skips the missing resource), so this test checks only the bucket step.
    boto3.client("cloudformation").create_stack(StackName="mdr-foundation", TemplateBody=BUCKET_TEMPLATE)
    boto3.client("s3").put_object(Bucket="mdr-cloudtrail-test", Key="a", Body=b"x")
    boto3.client("s3").create_bucket(Bucket="customer-data")
    rt = enabled(make_runtime(tmp_path))
    call(rt, H, "POST", "/cleanup", {"emptyBuckets": True})
    names = {b["Name"] for b in boto3.client("s3").list_buckets()["Buckets"]}
    assert "mdr-cloudtrail-test" not in names and "customer-data" in names


def test_non_stack_does_not_exist_error_is_error(tmp_path) -> None:
    cfn = _failing_cfn("NoSuchBucket")
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    rt = enabled(make_runtime(tmp_path, aws=FakeFactory(cloudformation=cfn, logs=logs)))
    cfn.delete_stack.side_effect = ClientError(
        {"Error": {"Code": "NoSuchBucket", "Message": "The specified bucket does not exist"}}, "DeleteStack")
    call(rt, H, "POST", "/cleanup", {})
    assert {r["status"] for r in call(rt, H, "GET", "/cleanup/status").body["results"]} == {"error"}
