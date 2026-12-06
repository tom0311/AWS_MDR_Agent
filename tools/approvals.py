"""Approval verification interface for CHANGE / DESTRUCTIVE tools.

Phase 1 ships only ``DenyAllApprovalVerifier``: every CHANGE and DESTRUCTIVE call is
refused until Phase 4 connects the Approval_Service (``verify_and_consume``). The
allow-all verifier exists for tests and is never selected by configuration.
"""

from __future__ import annotations

from typing import Protocol

from mdr_core.errors import UnauthorizedError


class ApprovalVerifier(Protocol):
    def verify(self, *, tool_name: str, args: dict, stages: tuple[str, ...], ctx, identity) -> None:
        """Raise ``UnauthorizedError`` unless every required approval stage is valid."""


class DenyAllApprovalVerifier:
    def verify(self, *, tool_name, args, stages, ctx, identity) -> None:
        raise UnauthorizedError("审批服务尚未启用，变更与删除类工具暂不可用。")


class AllowAllApprovalVerifier:
    """Tests only."""

    def verify(self, *, tool_name, args, stages, ctx, identity) -> None:
        return None


class DynamoDbApprovalVerifier:
    """Phase 4 verifier: consumes the PRIMARY / CONFIRM approvals through the Approval_Service.

    ``actorId`` comes from the verified identity, ``sessionId`` from the request context;
    neither is taken from the tool arguments.
    """

    _FIELDS = {"PRIMARY": "approvalId", "CONFIRM": "confirmApprovalId"}

    def __init__(self, service) -> None:
        self._service = service

    def verify(self, *, tool_name, args, stages, ctx, identity) -> None:
        actor = getattr(identity, "actor_id", "") if identity is not None else ""
        if not actor:
            raise UnauthorizedError()
        bound = ctx.with_(actorId=actor) if hasattr(ctx, "with_") else ctx
        for stage in stages:
            approval_id = args.get(self._FIELDS[stage]) if isinstance(args, dict) else None
            if not isinstance(approval_id, str) or not approval_id:
                raise UnauthorizedError("缺少审批。")
            self._service.verify_and_consume(approval_id, ctx=bound, tool_name=tool_name, args=args, stage=stage)


def verifier_from_settings(settings) -> ApprovalVerifier:
    """DynamoDB verifier when ``APPROVALS_TABLE_NAME`` is set; otherwise deny every approval (fail closed)."""
    table = getattr(settings, "approvals_table", "")
    if not table:
        return DenyAllApprovalVerifier()
    import boto3

    from .approval_service import ApprovalService

    return DynamoDbApprovalVerifier(ApprovalService(lambda: boto3.resource("dynamodb"), table))
