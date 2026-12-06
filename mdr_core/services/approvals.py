"""Approval API handlers (task 20.5, design §13, Req 11.5, 11.8-11.10).

* Identity comes only from ``OperationRequest.claims``: the Cognito authorizer result that the
  API Gateway adapter copied from ``requestContext.authorizer.claims``. Body fields never name
  a user. ``mdr_role`` is injected into the ID token by the Pre Token Generation trigger.
* ``RequestOrigin`` comes only from ``OperationRequest.channel``, set by the API Gateway adapter;
  every other entry point (Dev_Server, tool Lambdas, Runtime) has the ``agent`` channel and is
  refused by ``approve`` / ``reject``.
* Reads of an approval are limited to its requester or a user who may approve it.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from ..errors import NotFoundError, OperationDisabledError, UnauthenticatedError, UnauthorizedError, ValidationError

ROLES = ("MdrViewer", "MdrOperator", "MdrAdmin")
TABLE_ENV = "APPROVALS_TABLE_NAME"


@lru_cache(maxsize=4)
def _service_for(table: str):
    import boto3

    from tools.approval_service import ApprovalService

    return ApprovalService(lambda: boto3.resource("dynamodb"), table)


def service() -> Any:
    table = os.environ.get(TABLE_ENV, "").strip()
    if not table:
        raise OperationDisabledError("审批服务未启用。")
    return _service_for(table)


def _caller(op) -> tuple[str, str]:
    claims = op.claims or {}
    sub, role = claims.get("sub", ""), claims.get("mdr_role", "")
    if not sub:
        raise UnauthenticatedError()
    return sub, role if role in ROLES else ""


def _approver(op):
    from tools.approval_service import Approver

    sub, role = _caller(op)
    return Approver(sub=sub, role=role)


def _origin(op):
    from tools.approval_service import RequestOrigin

    return RequestOrigin(channel=op.channel or "agent")


def _public(approval) -> dict:
    data = approval.to_public()
    for private in ("clientIp", "userAgent"):
        data.pop(private, None)
    return {"approval": data}


def create_approval(op, rt) -> tuple[int, dict]:
    from tools.catalog import CATALOG

    sub, _ = _caller(op)
    body = op.body
    spec = CATALOG.get(body["toolName"])
    if spec is None or spec.risk not in ("CHANGE", "DESTRUCTIVE"):
        raise ValidationError("该工具不需要审批或不存在。", details={"field": "toolName"})
    ctx = op.ctx.with_(actorId=sub, sessionId=body["sessionId"])
    approval = service().create_pending(ctx=ctx, tool_name=body["toolName"], args=body["args"], risk=spec.risk,
                                        stage=body.get("stage", "PRIMARY"),
                                        parent_approval_id=body.get("parentApprovalId"), client=op.client)
    return 201, _public(approval)


def get_approval(op, rt) -> dict:
    from tools.approval_service import ADMIN_ROLES, OPERATOR_ROLES

    sub, role = _caller(op)
    svc = service()
    approval = svc.get(op.path_params["approvalId"])
    if approval is None:
        raise NotFoundError("审批不存在。")
    eligible = ADMIN_ROLES if approval.riskLevel == "DESTRUCTIVE" else OPERATOR_ROLES
    if sub != approval.actorId and role not in eligible:
        raise UnauthorizedError()
    return _public(approval)


def approve_approval(op, rt) -> dict:
    approval = service().approve(op.path_params["approvalId"], origin=_origin(op), approver=_approver(op),
                                 confirmation_phrase=op.body.get("confirmationPhrase"), client=op.client)
    return _public(approval)


def reject_approval(op, rt) -> dict:
    approval = service().reject(op.path_params["approvalId"], origin=_origin(op), approver=_approver(op))
    return _public(approval)
