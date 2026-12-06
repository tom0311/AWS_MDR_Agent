"""READ tool handlers. No handler here calls a write API."""

from __future__ import annotations

from mdr_core.orchestration import stack_ops as so
from mdr_core.services import checks, compliance, status
from mdr_core.services.cleanup import CLEANUP_STACKS
from mdr_core.services.common import error_code
from mdr_core.services.deploy import SECURITY_HUB_NOT_ENABLED, region_of, standard_arns

from . import op

FAILED_STATES = frozenset({"ROLLBACK_COMPLETE", "ROLLBACK_FAILED", "CREATE_FAILED", "DELETE_FAILED",
                           "UPDATE_ROLLBACK_FAILED", "UPDATE_FAILED", "IMPORT_ROLLBACK_FAILED"})


def _dep(args):
    return {"deploymentId": args["deploymentId"]}


def get_deployment_status(args, rt, ctx):
    return status.get_status_all(op(query=_dep(args), ctx=ctx), rt)


def check_prerequisites(args, rt, ctx):
    return checks.check_p1(op(body=_dep(args), ctx=ctx), rt)


def check_detection_status(args, rt, ctx):
    return checks.check_p2(op(body=_dep(args), ctx=ctx), rt)


def check_routing_status(args, rt, ctx):
    return checks.check_p3(op(body=_dep(args), ctx=ctx), rt)


def get_compliance_scores(args, rt, ctx):
    return compliance.get_compliance_scores(op(body=_dep(args), ctx=ctx), rt)


def get_health_checks(args, rt, ctx):
    return compliance.run_health_checks(op(body=_dep(args), ctx=ctx), rt)


def list_security_findings(args, rt, ctx):
    return compliance.list_findings(op(body=_dep(args), ctx=ctx), rt)


def get_remediation_history(args, rt, ctx):
    return compliance.get_remediation_history(op(body=_dep(args), ctx=ctx), rt)


def generate_delivery_report(args, rt, ctx):
    return compliance.generate_report(op(body={**_dep(args), "reportType": args["reportType"]}, ctx=ctx), rt)


def get_stack_failure_summary(args, rt, ctx):
    name = args["stackName"]
    cfn = rt.aws.client("cloudformation", region=region_of(args["deploymentId"]), target_account=True)
    info = so.get_stack_status(cfn, name)
    if not info:
        return {"stackName": name, "exists": False, "status": "", "failed": False, "reason": ""}
    failed = info["status"] in FAILED_STATES or info["status"].endswith("_FAILED")
    reason = (so.failure_reason(cfn, name) or info.get("reason", "")) if failed else ""
    return {"stackName": name, "exists": True, "status": info["status"], "failed": failed, "reason": reason}


def estimate_plan_changes(args, rt, ctx):
    """What deploying each phase would do now. Read-only: describe/list calls only."""
    dep = args["deploymentId"]
    region = region_of(dep)
    params = args.get("params") or {}
    cfn = rt.aws.client("cloudformation", region=region, target_account=True)
    plan: dict = {}
    for phase, name in (("p1", so.PHASE_STACKS["p1"].stack_name), ("p3", so.PHASE_STACKS["p3"].stack_name),
                        ("p4", so.ASR_STACK_NAME)):
        info = so.get_stack_status(cfn, name)
        current = info["status"] if info else None
        plan[phase] = {"stackName": name, "currentStatus": current or "NOT_FOUND",
                       "action": so.decide_stack_action(current)}

    gd = rt.aws.client("guardduty", region=region, target_account=True)
    sh = rt.aws.client("securityhub", region=region, target_account=True)
    components = [{"component": "guardduty", "action": "update" if gd.list_detectors().get("DetectorIds") else "create"}]
    try:
        sh.describe_hub()
        hub_enabled = True
    except Exception as exc:  # noqa: BLE001
        if error_code(exc) not in SECURITY_HUB_NOT_ENABLED:
            raise
        hub_enabled = False
    components.append({"component": "securityhub", "action": "skip" if hub_enabled else "create"})
    wanted = standard_arns(region, params)
    if wanted:
        enabled = ({s["StandardsArn"] for s in sh.get_enabled_standards().get("StandardsSubscriptions", [])}
                   if hub_enabled else set())
        missing = [a for a in wanted if a not in enabled]
        components.append({"component": "standards", "action": "subscribe" if missing else "skip",
                           "count": len(missing)})
    plan["p2"] = {"components": components}
    return {"deploymentId": dep, "region": region, "plan": plan, "cleanupStacks": list(CLEANUP_STACKS)}


def estimate_cleanup(args, rt, ctx):
    """Resource manifest and impacts for a cleanup (Phase 5). Read-only."""
    from mdr_core.services import destructive

    result = destructive.estimate(rt.aws, region_of(args["deploymentId"]),
                                  empty_buckets=bool(args.get("emptyBuckets")))
    return {"deploymentId": args["deploymentId"], **result}


def get_cleanup_job(args, rt, ctx):
    """The destructive job record; only ``status == COMPLETED`` means the cleanup is done."""
    from mdr_core.errors import NotFoundError

    job = rt.repo.get_cleanup_job(args["jobId"])
    if not job or job.get("kind") != "destructive" or job.get("targetDeploymentId") != args["deploymentId"]:
        raise NotFoundError("清理任务不存在。")
    return job
