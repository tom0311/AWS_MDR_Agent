"""Cleanup service (from the legacy dev_server cleanup endpoints; Requirements 2.1, 3.5, 6.3).

- Job state lives in the Repository (``get_cleanup_job``/``put_cleanup_job``) instead
  of the module-level ``_cleanup_state``, so it survives restarts and is visible to
  every process.
- ``start_cleanup`` and ``retry_cleanup`` are destructive. They are refused with
  OPERATION_DISABLED unless ``MDR_ENABLE_DESTRUCTIVE_API`` is true (off in Lambda,
  on by default in the Dev_Server), and a running job makes them return 409 CONFLICT.
- Result entries carry ``errorCode`` instead of the raw exception text.
- Only the stacks in ``CLEANUP_STACKS`` and the S3 buckets that are resources of those
  stacks are touched.
"""

from __future__ import annotations

import logging
import threading

from ..errors import ConflictError, OperationDisabledError
from .common import op_deployment_id, error_code, target_region

logger = logging.getLogger("mdr_core.cleanup")
_start_lock = threading.Lock()

# Reverse deployment order. Same list as the legacy dev_server ``_CLEANUP_STACKS``;
# unifying it with cleanup.py is a Phase 1 item (conflict C5).
CLEANUP_STACKS = (
    "mdr-asr-orchestrator",   # Phase 4 - official ASR
    "mdr-routing",            # Phase 3 - EventBridge/SNS
    "mdr-foundation",         # Phase 1 - CloudTrail/Config/FlowLogs/Budgets
    "MDR-CrossAccount-Role",  # Step 0 - trust role
)

FINISHED = ("deleted", "not_found", "already_deleted", "error")
SUCCESS = ("deleted", "not_found", "already_deleted")


def summarize_job(job: dict | None, now: float) -> dict:
    """Shape a stored cleanup job as the ``/cleanup/status`` response (legacy format)."""
    job = job or {"inProgress": False, "results": [], "startTime": None, "done": False}
    start = job.get("startTime")
    elapsed = int(now - start) if start else 0
    results = list(job.get("results") or [])
    done = bool(job.get("done", False))
    return {
        "inProgress": bool(job.get("inProgress", False)),
        "done": done,
        "results": results,
        "progress": f"{sum(1 for r in results if r.get('status') in FINISHED)}/{len(results)}",
        "elapsedTotal": elapsed,
        "success": all(r.get("status") in SUCCESS for r in results) if done else None,
        "hasErrors": any(r.get("status") == "error" for r in results),
    }


ASR_LOG_GROUP_PREFIXES = ("SO0111", "/aws/lambda/SO0111")


def cleanup_asr_log_groups(aws, region: str | None = None) -> list[str]:
    """Delete residual ASR log groups (CloudFormation leaves non-empty ones behind on rollback).

    Only groups whose names start with the official ASR solution id ``SO0111`` are touched.
    Failures are ignored, as in the legacy implementation. Returns the deleted names.
    """
    import logging

    log = logging.getLogger("mdr_core.cleanup")
    logs = aws.client("logs", region=region, target_account=True)
    deleted: list[str] = []
    for prefix in ASR_LOG_GROUP_PREFIXES:
        try:
            groups = logs.describe_log_groups(logGroupNamePrefix=prefix).get("logGroups", [])
        except Exception as exc:  # noqa: BLE001
            log.warning("asr log groups: list %s failed: %s", prefix, type(exc).__name__)
            continue
        for group in groups:
            name = group.get("logGroupName", "")
            if not name.startswith(prefix):
                continue
            try:
                logs.delete_log_group(logGroupName=name)
                deleted.append(name)
            except Exception as exc:  # noqa: BLE001
                log.warning("asr log groups: delete %s failed: %s", name, type(exc).__name__)
    return deleted


# ─── helpers ────────────────────────────────────────────────────────────────

def _require_enabled(rt) -> None:
    if not rt.settings.enable_destructive_api:
        raise OperationDisabledError("清理操作在当前环境中已禁用。")


def _stack_buckets(cfn, stack_name: str) -> list[str]:
    from botocore.exceptions import ClientError

    try:
        resources = cfn.list_stack_resources(StackName=stack_name).get("StackResourceSummaries", [])
    except ClientError:
        return []  # stack does not exist
    return [r["PhysicalResourceId"] for r in resources
            if r.get("ResourceType") == "AWS::S3::Bucket" and r.get("PhysicalResourceId")]


def _empty_and_delete_bucket(rt, bucket_name: str, region: str | None) -> None:
    bucket = rt.aws.resource("s3", region=region, target_account=True).Bucket(bucket_name)
    try:
        bucket.object_versions.all().delete()
    except Exception:  # noqa: BLE001 - unversioned bucket
        bucket.objects.all().delete()
    rt.aws.client("s3", region=region, target_account=True).delete_bucket(Bucket=bucket_name)


def _delete_buckets(rt, cfn, stacks, region) -> None:
    for stack_name in stacks:
        for bucket in _stack_buckets(cfn, stack_name):
            try:
                _empty_and_delete_bucket(rt, bucket, region)
            except Exception as exc:  # noqa: BLE001
                if error_code(exc) != "NoSuchBucket":
                    logger.warning("cleanup: bucket %s not deleted: %s", bucket, error_code(exc) or type(exc).__name__)


def _is_stack_missing(exc, stack_name: str) -> bool:
    """CloudFormation reports a missing stack as ValidationError 'Stack with id X does not exist'."""
    return error_code(exc) == "ValidationError" and f"Stack with id {stack_name} does not exist" in str(exc)


def _delete_stack(cfn, stack_name: str, role_arn: str | None = None) -> dict:
    """Delete one stack and wait. Returns the result entry for the job.

    ``role_arn``: CloudFormation service role that deletes the stack's resources (Phase 5).
    """
    from botocore.exceptions import ClientError

    try:
        stacks = cfn.describe_stacks(StackName=stack_name).get("Stacks", [])
        if stacks and stacks[0].get("StackStatus") == "DELETE_COMPLETE":
            return {"stack": stack_name, "status": "already_deleted"}
        cfn.delete_stack(StackName=stack_name, **({"RoleARN": role_arn} if role_arn else {}))
        cfn.get_waiter("stack_delete_complete").wait(StackName=stack_name,
                                                     WaiterConfig={"Delay": 10, "MaxAttempts": 60})
        return {"stack": stack_name, "status": "deleted"}
    except ClientError as exc:
        if _is_stack_missing(exc, stack_name):
            return {"stack": stack_name, "status": "not_found"}
        logger.warning("cleanup: stack %s failed: %s", stack_name, error_code(exc))
        return {"stack": stack_name, "status": "error", "errorCode": error_code(exc) or "ClientError"}
    except Exception as exc:  # noqa: BLE001 - waiter failure, timeouts
        logger.warning("cleanup: stack %s failed: %s", stack_name, type(exc).__name__)
        return {"stack": stack_name, "status": "error", "errorCode": "DELETE_FAILED"}


def _run(rt, fn, *args) -> None:
    if rt.background is not None:
        rt.background(fn, *args)
    else:
        fn(*args)


# ─── operations ─────────────────────────────────────────────────────────────

def cleanup_preflight(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op))
    cfn = rt.aws.client("cloudformation", region=region, target_account=True)
    s3 = rt.aws.client("s3", region=region, target_account=True)
    buckets = []
    for stack_name in CLEANUP_STACKS:
        for bucket in _stack_buckets(cfn, stack_name):
            try:
                resp = s3.list_objects_v2(Bucket=bucket, MaxKeys=5)
            except Exception:  # noqa: BLE001 - bucket already gone
                continue
            count = resp.get("KeyCount", 0)
            if count > 0:
                buckets.append({"bucket": bucket, "stack": stack_name,
                                "objectCount": "5+" if resp.get("IsTruncated") else count})
    return {"hasBucketsWithData": bool(buckets), "buckets": buckets}


def start_cleanup(op, rt) -> dict:
    _require_enabled(rt)
    options = dict(op.body or {})
    with _start_lock:
        current = rt.repo.get_cleanup_job()
        if current and current.get("inProgress"):
            raise ConflictError("清理任务已在进行中。")
        rt.repo.put_cleanup_job({"inProgress": True, "done": False, "startTime": rt.now(),
                                 "results": [{"stack": s, "status": "waiting"} for s in CLEANUP_STACKS]})
    region = target_region(rt, op_deployment_id(op))  # read before resetState clears the deployment records
    _run(rt, cleanup_worker, rt, options, region)
    return {"started": True, "message": "清理任务已启动"}


def cleanup_worker(rt, options: dict, region: str | None) -> None:
    job = rt.repo.get_cleanup_job() or {}
    job.update({"inProgress": True, "done": False})
    job.setdefault("results", [{"stack": s, "status": "waiting"} for s in CLEANUP_STACKS])
    try:
        if options.get("resetState"):
            rt.repo.clear_deployments()
        cfn = rt.aws.client("cloudformation", region=region, target_account=True)
        if options.get("emptyBuckets"):
            # Delete buckets first so CloudTrail cannot write new objects during stack deletion.
            _delete_buckets(rt, cfn, CLEANUP_STACKS, region)
        for i, stack_name in enumerate(CLEANUP_STACKS):
            job["results"][i] = {"stack": stack_name, "status": "deleting"}
            rt.repo.put_cleanup_job(job)
            job["results"][i] = _delete_stack(cfn, stack_name)
            rt.repo.put_cleanup_job(job)
        cleanup_asr_log_groups(rt.aws, region)
    except Exception as exc:  # noqa: BLE001 - never leave a job stuck in progress
        logger.warning("cleanup worker failed: %s", type(exc).__name__)
        for r in job["results"]:
            if r.get("status") in ("waiting", "deleting"):
                r.update({"status": "error", "errorCode": error_code(exc) or "CLEANUP_FAILED"})
    finally:
        job.update({"inProgress": False, "done": True})
        rt.repo.put_cleanup_job(job)


def cleanup_status(op, rt) -> dict:
    return summarize_job(rt.repo.get_cleanup_job(), rt.now())


def retry_cleanup(op, rt) -> dict:
    _require_enabled(rt)
    with _start_lock:
        job = rt.repo.get_cleanup_job() or {}
        if job.get("inProgress"):
            raise ConflictError("清理任务已在进行中。")
        failed = [r["stack"] for r in job.get("results", []) if r.get("status") == "error"]
        if not failed:
            return {"started": False, "message": "No failed stacks to retry"}
        job.update({"inProgress": True, "done": False, "startTime": rt.now()})
        rt.repo.put_cleanup_job(job)
    _run(rt, retry_worker, rt, target_region(rt, op_deployment_id(op)))
    return {"started": True, "message": f"Retrying {len(failed)} failed stacks"}


def retry_worker(rt, region: str | None) -> None:
    job = rt.repo.get_cleanup_job() or {"results": []}
    try:
        cfn = rt.aws.client("cloudformation", region=region, target_account=True)
        for i, r in enumerate(job.get("results", [])):
            if r.get("status") != "error":
                continue
            stack_name = r["stack"]
            job["results"][i] = {"stack": stack_name, "status": "deleting"}
            rt.repo.put_cleanup_job(job)
            # Always empty and delete the stack's buckets on retry.
            _delete_buckets(rt, cfn, [stack_name], region)
            job["results"][i] = _delete_stack(cfn, stack_name)
            rt.repo.put_cleanup_job(job)
            if stack_name == "mdr-asr-orchestrator" and job["results"][i]["status"] == "deleted":
                cleanup_asr_log_groups(rt.aws, region)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cleanup retry failed: %s", type(exc).__name__)
        for r in job.get("results", []):
            if r.get("status") == "deleting":
                r.update({"status": "error", "errorCode": error_code(exc) or "CLEANUP_FAILED"})
    finally:
        job.update({"inProgress": False, "done": True})
        rt.repo.put_cleanup_job(job)
