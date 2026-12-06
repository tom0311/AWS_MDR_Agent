"""Step Functions task steps for the Orchestrator Lambda (Requirements 2.3–2.5, 2.9, 14.3).

The state machine runs ``start_phase`` once, then polls ``check_phase`` until the result
is ``COMPLETE`` or ``FAILED``. Both return quickly (the Lambda times out after 5 minutes,
while the official ASR stack takes 15–20 minutes), so neither waits for stack creation.

- P1 / P3: CloudFormation from the templates bucket. P1 runs ``ensure_vpc_flow_logs``
  when the stack reaches COMPLETE.
- P2: direct API calls (``deploy_p2_direct``), finished in the start step.
- P4: the official ASR stack with fixed name, template URL and parameters.

Results are ``{"stackId", "status": COMPLETE|IN_PROGRESS|FAILED, ...}``; failures carry
``errorCode`` and a redacted ``reason``, never raw exception text.
"""

from __future__ import annotations

import logging

from ..errors import MdrError, ValidationError, error_code_for
from . import stack_ops as so

logger = logging.getLogger("mdr_core.orchestration")

DELETE_WAIT = {"delay": 10, "max_attempts": 24}   # stays inside the Lambda timeout
IN_PROGRESS_STATES = ("CREATE_IN_PROGRESS", "UPDATE_IN_PROGRESS", "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS",
                      "REVIEW_IN_PROGRESS", "DELETE_IN_PROGRESS")


def _stack_name(phase: str) -> str:
    if phase in so.PHASE_STACKS:
        return so.PHASE_STACKS[phase].stack_name
    if phase == "p4":
        return so.ASR_STACK_NAME
    raise ValidationError("未知的部署阶段。", details={"field": "phase"})


def _failed(rt, deployment_id: str, phase: str, exc: BaseException) -> dict:
    rt.repo.update_phase(deployment_id, phase, "failed")
    code, message, details = error_code_for(exc)
    logger.warning("orchestrator %s failed: %s %s", phase, code.value, details)
    return {"status": "FAILED", "errorCode": code.value, "reason": message}


def _region(deployment_id: str):
    from ..services.deploy import region_of

    return region_of(deployment_id)


DEPLOYABLE = ("p1", "p2", "p3", "p4")


def start_phase(rt, phase: str, deployment_id: str, params: dict | None) -> dict:
    params = params or {}
    if phase not in DEPLOYABLE:
        return {"status": "FAILED", "errorCode": "VALIDATION_FAILED", "reason": "未知的部署阶段。"}
    try:
        if phase == "p2":
            from ..services.deploy import deploy_p2_direct

            deploy_p2_direct(rt, deployment_id, params)  # writes running/done/failed itself
            return {"stackId": "", "status": "COMPLETE", "direct": True}

        name = _stack_name(phase)
        region = _region(deployment_id)
        rt.repo.update_phase(deployment_id, phase, "running")
        cfn = rt.aws.client("cloudformation", region=region, target_account=True)
        if phase == "p4":
            from ..services.cleanup import cleanup_asr_log_groups

            cleanup_asr_log_groups(rt.aws, region)

        info = so.get_stack_status(cfn, name)
        action = so.decide_stack_action(info["status"] if info else None)
        if action == "skip":
            return check_phase(rt, phase, deployment_id, info["stackId"] or name) | {"skipped": True}
        if action == "wait":
            return {"stackId": info["stackId"] or name, "status": "IN_PROGRESS"}
        if action == "recreate":
            cfn.delete_stack(StackName=name)
            so.wait_for(cfn, "stack_delete_complete", name, **DELETE_WAIT)

        if phase == "p4":
            resp = cfn.create_stack(
                StackName=name, TemplateURL=so.ASR_TEMPLATE_URL, Parameters=[dict(p) for p in so.ASR_PARAMETERS],
                Capabilities=list(so.ASR_CAPABILITIES),
                Tags=so.stack_tags("p4", deployment_id, {"Solution": "AWS-ASR-Official"}),
            )
        else:
            resp = cfn.create_stack(
                StackName=name, Parameters=so.build_cfn_params(phase, params),
                Capabilities=["CAPABILITY_NAMED_IAM", "CAPABILITY_AUTO_EXPAND"],
                Tags=so.stack_tags(phase, deployment_id), **rt.templates.template_args(phase),
            )
        return {"stackId": resp["StackId"], "status": "IN_PROGRESS"}
    except MdrError as exc:
        return _failed(rt, deployment_id, phase, exc)
    except Exception as exc:  # noqa: BLE001 - every failure becomes a FAILED result
        return _failed(rt, deployment_id, phase, exc)


def check_phase(rt, phase: str, deployment_id: str, stack_id: str = "") -> dict:
    if phase not in DEPLOYABLE:
        return {"status": "FAILED", "errorCode": "VALIDATION_FAILED", "reason": "未知的部署阶段。"}
    if phase == "p2":
        return {"status": "COMPLETE"}
    try:
        name = stack_id or _stack_name(phase)
        region = _region(deployment_id)
        cfn = rt.aws.client("cloudformation", region=region, target_account=True)
        info = so.get_stack_status(cfn, name)
        if not info:
            rt.repo.update_phase(deployment_id, phase, "failed")
            return {"status": "FAILED", "errorCode": "NOT_FOUND", "reason": "Stack not found"}
        status = info["status"]
        if status in so.COMPLETE:
            if phase == "p1":
                from ..services.deploy import ensure_vpc_flow_logs

                ensure_vpc_flow_logs(rt.aws, region)
            rt.repo.update_phase(deployment_id, phase, "done")
            return {"stackId": info["stackId"], "status": "COMPLETE"}
        if status in IN_PROGRESS_STATES or (status.endswith("_IN_PROGRESS") and "ROLLBACK" not in status):
            return {"stackId": info["stackId"], "status": "IN_PROGRESS"}
        if "ROLLBACK" in status or "FAILED" in status:
            rt.repo.update_phase(deployment_id, phase, "failed")
            reason = so.failure_reason(cfn, name) or info.get("reason", "")
            return {"stackId": info["stackId"], "status": "FAILED", "errorCode": "STACK_" + status,
                    "reason": reason}
        return {"stackId": info["stackId"], "status": "IN_PROGRESS"}
    except Exception as exc:  # noqa: BLE001
        return _failed(rt, deployment_id, phase, exc)
