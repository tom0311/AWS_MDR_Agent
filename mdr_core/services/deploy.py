"""Phase deployment (from ``dev_server.py`` cloud mode; Requirements 2.1, 2.4–2.6, 2.10, 14.3).

- P1 / P3: CloudFormation stacks ``mdr-foundation`` / ``mdr-routing`` using the shared
  ``decide_stack_action`` table. P1 always finishes with ``ensure_vpc_flow_logs``.
- P2: idempotent direct API calls (GuardDuty, Security Hub, standards).
- P4: the official ASR stack ``mdr-asr-orchestrator``.

Region: taken from the deployment the user selected (``deploy-<account>-<region>``),
not from the caller's default AWS region.

Failure: the phase is written ``failed`` before an ``MdrError`` is raised, so wizard
polling sees a consistent state. Error responses carry stable codes; AWS error text
is only logged (redacted).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..errors import (
    CALL_ORIGIN_ATTR,
    AwsCallError,
    CallOrigin,
    ErrorCode,
    MdrError,
    ValidationError,
    classify_client_error,
)
from ..orchestration import stack_ops as so

logger = logging.getLogger("mdr_core.deploy")

FLOW_LOG_GROUP = "/mdr/vpc-flow-logs"
FLOW_LOG_ROLE = "mdr-flow-logs-role"
FLOW_LOG_TAGS = [{"Key": "Project", "Value": "MDR-Deploy-Wizard"}, {"Key": "ManagedBy", "Value": "mdr-tool"}]

CFN_CREATE_WAIT = {"delay": 10, "max_attempts": 60}
ASR_WAIT = {"delay": 15, "max_attempts": 90}
POLL = {"delay": 10, "max_attempts": 90}


def region_of(deployment_id: str) -> str | None:
    parts = deployment_id.split("-", 2)
    return parts[2] if len(parts) == 3 and parts[0] == "deploy" else None


def _sleep(rt, seconds: float) -> None:
    (getattr(rt, "sleep", None) or time.sleep)(seconds)


def _deploy_error(exc: BaseException, phase: str, stack_name: str | None) -> MdrError:
    """Wrap ``exc`` as an MdrError that keeps the correct error class and adds safe details."""
    from botocore.exceptions import ClientError

    if isinstance(exc, MdrError):
        exc.details.setdefault("phase", phase)
        return exc
    details: dict[str, str] = {"phase": phase}
    if stack_name:
        details["stackName"] = stack_name
    if isinstance(exc, ClientError):
        origin = getattr(exc, CALL_ORIGIN_ATTR, None) or CallOrigin()
        code = classify_client_error(exc, origin=origin)
        details["awsErrorCode"] = str(exc.response.get("Error", {}).get("Code", ""))
        return MdrError(f"部署 {phase.upper()} 失败：调用 AWS 服务出错。", code=code, details=details)
    return AwsCallError(f"部署 {phase.upper()} 失败，请查看服务端日志。", details=details)


# ─── VPC Flow Logs (P1 post-step) ───────────────────────────────────────────

def ensure_vpc_flow_logs(aws, region: str | None = None) -> dict:
    """Create Flow Logs only for VPCs that have none. Missing log group or role: do nothing."""
    summary: dict[str, Any] = {"created": [], "skipped": [], "failed": [], "reason": ""}
    logs = aws.client("logs", region=region, target_account=True)
    iam = aws.client("iam", region=region, target_account=True)
    ec2 = aws.client("ec2", region=region, target_account=True)
    try:
        groups = logs.describe_log_groups(logGroupNamePrefix=FLOW_LOG_GROUP).get("logGroups", [])
        if not any(g.get("logGroupName") == FLOW_LOG_GROUP for g in groups):
            summary["reason"] = "log_group_missing"
            logger.info("flow logs: log group %s not found, skipping", FLOW_LOG_GROUP)
            return summary
    except Exception as exc:  # noqa: BLE001 - legacy behaviour: skip on any lookup failure
        summary["reason"] = "log_group_unverified"
        logger.warning("flow logs: cannot verify log group: %s", type(exc).__name__)
        return summary
    try:
        role_arn = iam.get_role(RoleName=FLOW_LOG_ROLE)["Role"]["Arn"]
    except Exception as exc:  # noqa: BLE001
        summary["reason"] = "role_missing"
        logger.warning("flow logs: cannot find %s: %s", FLOW_LOG_ROLE, type(exc).__name__)
        return summary

    for vpc in ec2.describe_vpcs().get("Vpcs", []):
        vpc_id = vpc["VpcId"]
        existing = ec2.describe_flow_logs(Filter=[{"Name": "resource-id", "Values": [vpc_id]}]).get("FlowLogs", [])
        if existing:
            summary["skipped"].append(vpc_id)
            continue
        try:
            ec2.create_flow_logs(
                ResourceIds=[vpc_id], ResourceType="VPC", TrafficType="ALL", LogGroupName=FLOW_LOG_GROUP,
                DeliverLogsPermissionArn=role_arn,
                TagSpecifications=[{"ResourceType": "vpc-flow-log", "Tags": FLOW_LOG_TAGS}],
            )
            summary["created"].append(vpc_id)
        except Exception as exc:  # noqa: BLE001 - one VPC failing must not stop the others
            summary["failed"].append(vpc_id)
            logger.warning("flow logs: create failed for %s: %s", vpc_id, type(exc).__name__)
    return summary


# ─── P1 / P3 (CloudFormation) ───────────────────────────────────────────────

def _wait_until_settled(rt, cfn, stack_name: str) -> str | None:
    """Poll until the stack is not in a *_IN_PROGRESS state; return the final status."""
    status = None
    for _ in range(POLL["max_attempts"]):
        info = so.get_stack_status(cfn, stack_name)
        status = info["status"] if info else None
        if so.decide_stack_action(status) != "wait":
            return status
        _sleep(rt, POLL["delay"])
    raise AwsCallError("等待堆栈状态稳定超时。", details={"stackName": stack_name})


def deploy_cfn_phase(rt, phase: str, deployment_id: str, params: dict | None) -> dict:
    stack = so.PHASE_STACKS[phase]
    region = region_of(deployment_id)
    rt.repo.update_phase(deployment_id, phase, "running")
    try:
        cfn = rt.aws.client("cloudformation", region=region, target_account=True)
        info = so.get_stack_status(cfn, stack.stack_name)
        status = info["status"] if info else None
        action = so.decide_stack_action(status)
        resumed = False

        if action == "wait":
            status = _wait_until_settled(rt, cfn, stack.stack_name)
            action = so.decide_stack_action(status)
            resumed = True

        if action == "skip":
            if phase == "p1":
                ensure_vpc_flow_logs(rt.aws, region)
            rt.repo.update_phase(deployment_id, phase, "done")
            result = {"phase": phase, "status": "done", "stackName": stack.stack_name}
            if resumed:
                return {**result, "resumed": True}
            return {**result, "skipped": True,
                    "message": f"Stack {stack.stack_name} already exists ({status}), skipped."}

        if action == "recreate":
            cfn.delete_stack(StackName=stack.stack_name)
            so.wait_for(cfn, "stack_delete_complete", stack.stack_name, **CFN_CREATE_WAIT)

        cfn.create_stack(
            StackName=stack.stack_name,
            Parameters=so.build_cfn_params(phase, params),
            Capabilities=["CAPABILITY_NAMED_IAM"],
            Tags=so.stack_tags(phase, deployment_id),
            **rt.templates.template_args(phase),
        )
        so.wait_for(cfn, "stack_create_complete", stack.stack_name, **CFN_CREATE_WAIT)
        if phase == "p1":
            ensure_vpc_flow_logs(rt.aws, region)
        rt.repo.update_phase(deployment_id, phase, "done")
        return {"phase": phase, "status": "done", "stackName": stack.stack_name}
    except Exception as exc:  # noqa: BLE001
        rt.repo.update_phase(deployment_id, phase, "failed")
        logger.warning("deploy %s failed: %s", phase, exc)
        raise _deploy_error(exc, phase, stack.stack_name) from exc


# ─── operation entry point ──────────────────────────────────────────────────

def deploy_phase(op, rt) -> Any:
    phase = op.path_params["phase"]
    deployment_id = op.body["deploymentId"]
    params = op.body.get("params") or {}

    if rt.deploy_mode == "step_functions":
        return start_deployment_execution(rt, phase, deployment_id, params)
    if phase in so.PHASE_STACKS:
        return deploy_cfn_phase(rt, phase, deployment_id, params)
    if phase == "p2":
        return deploy_p2_direct(rt, deployment_id, params)
    if phase == "p4":
        if rt.background is not None:
            # The official ASR stack takes 15-20 minutes; run it off the request path.
            rt.repo.update_phase(deployment_id, "p4", "running")
            rt.background(_run_p4_background, rt, deployment_id, params)
            return 202, {"phase": "p4", "status": "running",
                         "message": "Official ASR deployment started; poll phase status for completion."}
        return deploy_p4_official_asr(rt, deployment_id, params)
    raise ValidationError("未知的部署阶段。", details={"field": "path.phase"})


def _run_p4_background(rt, deployment_id: str, params: dict) -> None:
    try:
        deploy_p4_official_asr(rt, deployment_id, params)
    except MdrError as exc:
        logger.warning("background p4 failed: %s %s", exc.code.value, exc.details)


# ─── P2 (direct API, idempotent) ────────────────────────────────────────────

STANDARD_PATHS = {
    "fsbp": "standards/aws-foundational-security-best-practices/v/1.0.0",
    "cis": "standards/cis-aws-foundations-benchmark/v/1.4.0",
    "pci": "standards/pci-dss/v/3.2.1",
}
SECURITY_HUB_NOT_ENABLED = {"InvalidAccessException", "ResourceNotFoundException"}


def _partition(region: str) -> str:
    return "aws-us-gov" if region.startswith("us-gov-") else "aws"


def standard_arns(region: str, params: dict) -> list[str]:
    return [f"arn:{_partition(region)}:securityhub:{region}::{path}"
            for key, path in STANDARD_PATHS.items() if params.get(key) == "true"]


def _error_code(exc: BaseException) -> str:
    return str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))


def deploy_p2_direct(rt, deployment_id: str, params: dict) -> dict:
    region = region_of(deployment_id) or rt.aws.region_name()
    freq = "FIFTEEN_MINUTES" if params.get("guardduty_frequency") == "15" else "SIX_HOURS"
    components: list[dict] = []
    results: list[str] = []
    rt.repo.update_phase(deployment_id, "p2", "running")

    def fail(component: str, exc: BaseException):
        components.append({"component": component, "action": "failed", "detail": "调用 AWS 服务失败",
                           "resourceId": None})
        results.append(f"{component}: 失败")
        rt.repo.update_phase(deployment_id, "p2", "failed")
        logger.warning("p2 %s failed: %s", component, exc)
        err = _deploy_error(exc, "p2", None)
        err.details["component"] = component
        return err

    gd = rt.aws.client("guardduty", region=region, target_account=True)
    sh = rt.aws.client("securityhub", region=region, target_account=True)

    # 1. GuardDuty: update an existing detector, otherwise create one.
    try:
        detector_ids = gd.list_detectors().get("DetectorIds", [])
        if detector_ids:
            det_id = detector_ids[0]
            gd.update_detector(DetectorId=det_id, FindingPublishingFrequency=freq)
            components.append({"component": "guardduty", "action": "updated", "detail": f"频率已更新为 {freq}",
                               "resourceId": det_id})
            results.append(f"GuardDuty: 已存在，已更新配置（ID={det_id}，频率={freq}）")
        else:
            det_id = gd.create_detector(Enable=True, FindingPublishingFrequency=freq)["DetectorId"]
            components.append({"component": "guardduty", "action": "created", "detail": f"已创建，频率 {freq}",
                               "resourceId": det_id})
            results.append(f"GuardDuty: 已创建（ID={det_id}）")
    except Exception as exc:  # noqa: BLE001
        raise fail("guardduty", exc) from exc

    # 2. Security Hub: skip when already enabled.
    try:
        try:
            sh.describe_hub()
            enabled = True
        except Exception as exc:  # noqa: BLE001
            if _error_code(exc) not in SECURITY_HUB_NOT_ENABLED:
                raise
            enabled = False
        if enabled:
            components.append({"component": "securityhub", "action": "skipped", "detail": "已启用",
                               "resourceId": None})
            results.append("Security Hub: 已存在，已跳过")
        else:
            try:
                sh.enable_security_hub(EnableDefaultStandards=False)
                components.append({"component": "securityhub", "action": "created", "detail": "已启用",
                                   "resourceId": None})
                results.append("Security Hub: 已启用")
            except Exception as exc:  # noqa: BLE001
                if _error_code(exc) != "ResourceConflictException" and "already subscribed" not in str(exc).lower():
                    raise
                components.append({"component": "securityhub", "action": "skipped", "detail": "已启用",
                                   "resourceId": None})
                results.append("Security Hub: 已存在，已跳过")
    except Exception as exc:  # noqa: BLE001
        raise fail("securityhub", exc) from exc

    # 3. Standards: subscribe only the requested ones that are missing.
    wanted = standard_arns(region, params)
    if wanted:
        try:
            enabled_arns = {s["StandardsArn"] for s in sh.get_enabled_standards().get("StandardsSubscriptions", [])}
            to_add = [arn for arn in wanted if arn not in enabled_arns]
            if to_add:
                sh.batch_enable_standards(StandardsSubscriptionRequests=[{"StandardsArn": a} for a in to_add])
                components.append({"component": "standards", "action": "updated", "detail": f"新增 {len(to_add)} 个",
                                   "resourceId": None})
                results.append(f"合规标准: 新增 {len(to_add)} 个")
            else:
                components.append({"component": "standards", "action": "skipped", "detail": "已全部订阅",
                                   "resourceId": None})
                results.append("合规标准: 已全部订阅（跳过）")
        except Exception as exc:  # noqa: BLE001
            raise fail("standards", exc) from exc

    rt.repo.update_phase(deployment_id, "p2", "done")
    return {"phase": "p2", "status": "done", "components": components, "results": results}


# ─── P4 (official ASR) ──────────────────────────────────────────────────────

def deploy_p4_official_asr(rt, deployment_id: str, params: dict) -> dict:
    """Deploy the official AWS Automated Security Response stack.

    Stack name and template URL are fixed; request ``params`` do not influence them.
    """
    from .cleanup import cleanup_asr_log_groups

    name = so.ASR_STACK_NAME
    region = region_of(deployment_id)
    rt.repo.update_phase(deployment_id, "p4", "running")
    try:
        cfn = rt.aws.client("cloudformation", region=region, target_account=True)
        # Residual log groups from an earlier failed ASR install break re-creation.
        cleanup_asr_log_groups(rt.aws, region)

        info = so.get_stack_status(cfn, name)
        status = info["status"] if info else None
        action = so.decide_stack_action(status)

        if action == "skip":
            rt.repo.update_phase(deployment_id, "p4", "done")
            return {"phase": "p4", "status": "done", "stackName": name, "skipped": True,
                    "message": f"Official ASR stack already deployed ({status}), skipped."}
        if action == "wait":
            so.wait_for(cfn, "stack_create_complete", name, **ASR_WAIT)
            rt.repo.update_phase(deployment_id, "p4", "done")
            return {"phase": "p4", "status": "done", "stackName": name, "resumed": True}
        if action == "recreate":
            cfn.delete_stack(StackName=name)
            so.wait_for(cfn, "stack_delete_complete", name, **CFN_CREATE_WAIT)

        cfn.create_stack(
            StackName=name,
            TemplateURL=so.ASR_TEMPLATE_URL,
            Parameters=[dict(p) for p in so.ASR_PARAMETERS],
            Capabilities=list(so.ASR_CAPABILITIES),
            Tags=so.stack_tags("p4", deployment_id, {"Solution": "AWS-ASR-Official"}),
        )
        so.wait_for(cfn, "stack_create_complete", name, **ASR_WAIT)
        rt.repo.update_phase(deployment_id, "p4", "done")
        return {"phase": "p4", "status": "done", "stackName": name}
    except Exception as exc:  # noqa: BLE001
        rt.repo.update_phase(deployment_id, "p4", "failed")
        logger.warning("deploy p4 failed: %s", exc)
        raise _deploy_error(exc, "p4", name) from exc


# Lambda wiring (task 9.4).


def start_deployment_execution(rt, phase: str, deployment_id: str, params: dict) -> dict:
    """Lambda path: start the MDR-DeployOrchestrator Step Functions execution and return at once."""
    import json
    import uuid

    from ..errors import ConfigError

    if not rt.state_machine_arn:
        raise ConfigError("缺少 STATE_MACHINE_ARN 配置。")
    rt.repo.update_phase(deployment_id, phase, "running")
    try:
        sfn = rt.aws.client("stepfunctions", target_account=False)
        execution = sfn.start_execution(
            stateMachineArn=rt.state_machine_arn,
            name=f"{deployment_id}-{phase}-{uuid.uuid4().hex[:6]}"[:80],
            input=json.dumps({"phase": phase, "deploymentId": deployment_id, "params": params}),
        )
    except Exception as exc:  # noqa: BLE001
        rt.repo.update_phase(deployment_id, phase, "failed")
        raise _deploy_error(exc, phase, None) from exc
    return {"executionArn": execution["executionArn"], "phase": phase, "status": "running"}
