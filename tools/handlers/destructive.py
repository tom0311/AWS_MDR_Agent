"""DESTRUCTIVE tool handlers. Reached only after two approvals are verified (Phase 5).

Deletable resources are fixed by code (``mdr_core.services.destructive.is_allowed``): the
``CLEANUP_STACKS``, ``mdr-*`` S3 buckets and the ASR ``SO0111*`` log groups. The cleanup tool
deletes only the approved manifest.
"""

from __future__ import annotations

from mdr_core.errors import ConflictError, NotFoundError, OperationDisabledError
from mdr_core.orchestration import stack_ops as so
from mdr_core.repositories.base import PHASES
from mdr_core.services import cleanup
from mdr_core.services.deploy import region_of

from . import op
from .read import FAILED_STATES


def cleanup_mdr_resources(args, rt, ctx):
    """Delete exactly the approved manifest, verify every entry live, return the job record.

    The manifest is part of the approved arguments (PRIMARY and CONFIRM bind its hash), so it
    is the only deletion scope; resources are not rediscovered here. ``reset_deployment_state``
    is a separate tool with its own approval pair.
    """
    from mdr_core.services import destructive

    manifest = destructive.require_canonical(args["manifest"])
    job_id = "destructive-" + args["idempotencyKey"]
    return destructive.execute(rt, region_of(args["deploymentId"]), args["deploymentId"], manifest, job_id)


def delete_failed_stack(args, rt, ctx):
    name = args["stackName"]
    cfn = rt.aws.client("cloudformation", region=region_of(args["deploymentId"]), target_account=True)
    info = so.get_stack_status(cfn, name)
    if not info:
        raise NotFoundError(f"堆栈 {name} 不存在。")
    if info["status"] not in FAILED_STATES:
        raise ConflictError(f"堆栈 {name} 当前状态为 {info['status']}，只有失败状态的堆栈可以删除。")
    return cleanup._delete_stack(cfn, name)


def reset_deployment_state(args, rt, ctx):
    dep = args["deploymentId"]
    record = rt.repo.get_deployment(dep)
    if not record:
        raise NotFoundError("部署记录不存在。")
    record["phases"] = {p: "pending" for p in PHASES}
    rt.repo.put_deployment(record)
    return {"deploymentId": dep, "phases": record["phases"]}


def enable_automatic_remediation(args, rt, ctx):
    # The official ASR template exposes no automatic/manual switch in this code base yet
    # (design §10.1); refuse until the mechanism is confirmed.
    raise OperationDisabledError("自动修复切换暂未开放。")
