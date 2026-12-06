"""CHANGE tool handlers. Reached only after an approval is verified (Phase 4)."""

from __future__ import annotations

from mdr_core.errors import ConflictError
from mdr_core.services import auth, deploy, optional, sns

from . import op


def initialize_target_account(args, rt, ctx):
    return auth.initialize_auth(op(body={"accountId": args["accountId"], "region": args["region"]}, ctx=ctx), rt)


def deploy_phase(args, rt, ctx):
    result = deploy.deploy_phase(op(path_params={"phase": args["phase"]},
                                    body={"deploymentId": args["deploymentId"], "params": args.get("params") or {}},
                                    ctx=ctx), rt)
    return result[1] if isinstance(result, tuple) else result


def deploy_optional_control(args, rt, ctx):
    return optional.deploy_optional_item(op(body={"deploymentId": args["deploymentId"], "item": args["item"]},
                                            ctx=ctx), rt)


def subscribe_notification_email(args, rt, ctx):
    return sns.subscribe_email(op(body={"deploymentId": args["deploymentId"], "email": args["email"]}, ctx=ctx), rt)


def send_test_notification(args, rt, ctx):
    return sns.send_test_notification(op(body={"deploymentId": args["deploymentId"]}, ctx=ctx), rt)


def retry_failed_deployment(args, rt, ctx):
    phase = args["phase"]
    current = rt.repo.list_phase_statuses(args["deploymentId"]).get(phase, "pending")
    if current != "failed":
        raise ConflictError(f"{phase.upper()} 当前状态为 {current}，只有 failed 的 Phase 可以重试。")
    return deploy_phase(args, rt, ctx)
