"""Approval_Service (design §13, Requirements 11.1–11.5, 11.8, 11.9).

Table ``MDR-AgentApprovals`` (partition key ``approvalId``, TTL attribute ``expiresAt``).

- ``create_pending`` records what the user is asked to approve, bound to the
  initiating actor/session, the deployment, the tool and ``arguments_hash``.
- ``approve`` / ``reject`` accept only the frontend approval route
  (``RequestOrigin.channel == "frontend-approval-ui"``) and check the approver's role.
- ``verify_and_consume`` is the execution-time check: one conditional ``UpdateItem``
  moves ``APPROVED`` to ``USED`` only when every binding matches. Every denial is
  audited with a reason and raised as ``UnauthorizedError``; any storage error fails
  closed.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from botocore.exceptions import ClientError

from mdr_core.errors import ConflictError, NotFoundError, UnauthorizedError, ValidationError

from . import audit
from .audit import arguments_hash
from .catalog import CATALOG

FRONTEND_CHANNEL = "frontend-approval-ui"
DEFAULT_TABLE = "MDR-AgentApprovals"
DEFAULT_TTL_SECONDS = 900

PENDING, APPROVED, USED, EXPIRED, REJECTED = "PENDING", "APPROVED", "USED", "EXPIRED", "REJECTED"
PRIMARY, CONFIRM = "PRIMARY", "CONFIRM"

OPERATOR_ROLES = frozenset({"MdrOperator", "MdrAdmin"})
ADMIN_ROLES = frozenset({"MdrAdmin"})

# verify_and_consume denial reasons
NOT_FOUND, ALREADY_USED, EXPIRED_REASON, REJECTED_REASON = "NOT_FOUND", "ALREADY_USED", "EXPIRED", "REJECTED"
BINDING_MISMATCH, NOT_APPROVED, UNAVAILABLE = "BINDING_MISMATCH", "NOT_APPROVED", "UNAVAILABLE"

_DENIED_MESSAGE = "审批无效，操作被拒绝。"


@dataclass(frozen=True)
class RequestOrigin:
    channel: str = "agent"


@dataclass(frozen=True)
class Approver:
    sub: str
    role: str


@dataclass(frozen=True)
class Approval:
    approvalId: str
    actorId: str
    sessionId: str
    deploymentId: str
    toolName: str
    argumentsHash: str
    riskLevel: str
    stage: str
    status: str
    expiresAt: int
    createdAt: str
    parentApprovalId: str | None = None
    approvedBy: str | None = None
    approvedAt: str | None = None
    usedAt: str | None = None
    # Where the request came from (API Gateway source IP / User-Agent), for the audit alarm
    # "approval request does not come from the session's frontend". Not used for decisions.
    clientIp: str | None = None
    userAgent: str | None = None

    def to_public(self) -> dict:
        """All fields; the record holds no secrets (hash of arguments only)."""
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_item(cls, item: dict) -> "Approval":
        def opt(key: str) -> str | None:
            value = item.get(key)
            return str(value) if value is not None else None

        return cls(
            approvalId=str(item["approvalId"]), actorId=str(item.get("actorId", "")),
            sessionId=str(item.get("sessionId", "")), deploymentId=str(item.get("deploymentId", "")),
            toolName=str(item.get("toolName", "")), argumentsHash=str(item.get("argumentsHash", "")),
            riskLevel=str(item.get("riskLevel", "")), stage=str(item.get("stage", "")),
            status=str(item.get("status", "")), expiresAt=int(item.get("expiresAt", 0)),
            createdAt=str(item.get("createdAt", "")), parentApprovalId=opt("parentApprovalId"),
            approvedBy=opt("approvedBy"), approvedAt=opt("approvedAt"), usedAt=opt("usedAt"),
            clientIp=opt("clientIp"), userAgent=opt("userAgent"))


def _client_field(client: dict | None, key: str) -> str | None:
    value = (client or {}).get(key)
    return value[:256] if isinstance(value, str) and value else None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_conditional_failure(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


class ApprovalService:
    def __init__(self, table_factory: Callable[[], Any], table_name: str = DEFAULT_TABLE, *,
                 clock: Callable[[], datetime] = _utcnow, ttl_seconds: int = DEFAULT_TTL_SECONDS,
                 audit: Callable[[dict], Any] = audit.write):
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self._factory = table_factory
        self._table_name = table_name
        self._clock = clock
        self._ttl = ttl_seconds
        self._audit = audit

    # ── helpers ────────────────────────────────────────────────────────────
    def _table(self):
        return self._factory().Table(self._table_name)

    def _now(self) -> datetime:
        return self._clock()

    def _emit(self, event: str, *, approval_id: str = "", reason: str = "", **fields: Any) -> None:
        record = {"timestamp": self._now().isoformat(), "event": event, "approvalId": approval_id}
        if reason:
            record["reason"] = reason
        record.update({k: v for k, v in fields.items() if v not in (None, "")})
        self._audit(record)

    def _get(self, approval_id: str) -> Approval | None:
        item = self._table().get_item(Key={"approvalId": approval_id}, ConsistentRead=True).get("Item")
        return Approval.from_item(item) if item else None

    def get(self, approval_id: str) -> Approval | None:
        """Read one approval (strongly consistent); None when it does not exist."""
        return self._get(approval_id)

    # ── create ─────────────────────────────────────────────────────────────
    def create_pending(self, *, ctx, tool_name: str, args: dict, risk: str, stage: str = PRIMARY,
                       parent_approval_id: str | None = None, client: dict | None = None) -> Approval:
        spec = CATALOG.get(tool_name)
        if spec is None:
            raise ValidationError("工具不存在。")
        if risk != spec.risk or risk not in ("CHANGE", "DESTRUCTIVE"):
            raise ValidationError("风险等级与工具不符。")
        if stage not in (PRIMARY, CONFIRM):
            raise ValidationError("审批阶段无效。")
        if stage == CONFIRM and risk != "DESTRUCTIVE":
            raise ValidationError("只有删除类工具需要二次确认。")
        actor, session = getattr(ctx, "actorId", ""), getattr(ctx, "sessionId", "")
        if not actor or not session:
            raise ValidationError("缺少发起者或会话信息。")
        deployment = args.get("deploymentId") if isinstance(args, dict) else None
        if not isinstance(deployment, str) or not deployment:
            raise ValidationError("缺少 deploymentId。")
        digest = arguments_hash(args)

        if stage == CONFIRM:
            parent = self._get(parent_approval_id) if parent_approval_id else None
            if (parent is None or parent.status != APPROVED or parent.stage != PRIMARY
                    or (parent.actorId, parent.sessionId, parent.toolName, parent.argumentsHash,
                        parent.deploymentId) != (actor, session, tool_name, digest, deployment)):
                raise ValidationError("二次确认缺少有效的一次审批。")
        elif parent_approval_id:
            raise ValidationError("一次审批不能指定父审批。")

        now = self._now()
        approval = Approval(
            approvalId=str(uuid.uuid4()), actorId=actor, sessionId=session, deploymentId=deployment,
            toolName=tool_name, argumentsHash=digest, riskLevel=risk, stage=stage, status=PENDING,
            expiresAt=int(now.timestamp()) + self._ttl, createdAt=now.isoformat(),
            parentApprovalId=parent_approval_id if stage == CONFIRM else None,
            clientIp=_client_field(client, "clientIp"), userAgent=_client_field(client, "userAgent"))
        self._table().put_item(Item=approval.to_public(),
                               ConditionExpression="attribute_not_exists(approvalId)")
        self._emit("approval_created", approval_id=approval.approvalId, toolName=tool_name, risk=risk,
                   stage=stage, actorId=actor, sessionId=session, deploymentId=deployment,
                   argumentsHash=digest)
        return approval

    # ── approve / reject ───────────────────────────────────────────────────
    def _require_frontend(self, event: str, approval_id: str, origin: RequestOrigin | None,
                          approver: Approver | None) -> None:
        if getattr(origin, "channel", None) != FRONTEND_CHANNEL:
            self._emit(event, approval_id=approval_id, reason="AGENT_ORIGIN",
                       approvedBy=getattr(approver, "sub", ""))
            raise UnauthorizedError()

    def _transition(self, approval_id: str, to_status: str, *, approver: Approver, event: str) -> Approval:
        now = self._now()
        iso = now.isoformat()
        try:
            resp = self._table().update_item(
                Key={"approvalId": approval_id},
                UpdateExpression="SET #s = :new, approvedBy = :by, approvedAt = :at",
                ConditionExpression="#s = :pending AND expiresAt > :now",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":new": to_status, ":by": approver.sub, ":at": iso,
                                           ":pending": PENDING, ":now": int(now.timestamp())},
                ReturnValues="ALL_NEW")
        except ClientError as exc:
            if not _is_conditional_failure(exc):
                raise
            current = self._get(approval_id)
            if current is None:
                raise NotFoundError("审批不存在。") from exc
            self._emit(event + "_denied", approval_id=approval_id, reason="NOT_PENDING_OR_EXPIRED",
                       status=current.status, approvedBy=approver.sub)
            raise ConflictError() from exc
        return Approval.from_item(resp["Attributes"])

    def approve(self, approval_id: str, *, origin: RequestOrigin | None, approver: Approver,
                confirmation_phrase: str | None = None, client: dict | None = None) -> Approval:
        self._require_frontend("approval_denied", approval_id, origin, approver)
        current = self._get(approval_id)
        if current is None:
            raise NotFoundError("审批不存在。")
        allowed = ADMIN_ROLES if current.riskLevel == "DESTRUCTIVE" else OPERATOR_ROLES
        if not approver.sub or approver.role not in allowed:
            self._emit("approval_denied", approval_id=approval_id, reason="ROLE_INSUFFICIENT",
                       approvedBy=approver.sub, role=approver.role, risk=current.riskLevel)
            raise UnauthorizedError()
        if current.riskLevel == "DESTRUCTIVE" and current.stage == CONFIRM:
            if confirmation_phrase != f"DELETE {current.deploymentId}":
                self._emit("approval_denied", approval_id=approval_id, reason="CONFIRMATION_MISMATCH",
                           approvedBy=approver.sub)
                raise ValidationError("确认短语不正确。")
        approved = self._transition(approval_id, APPROVED, approver=approver, event="approval")
        ip, agent = _client_field(client, "clientIp"), _client_field(client, "userAgent")
        mismatch = bool(client) and (ip != current.clientIp or agent != current.userAgent)
        self._emit("approval_approved", approval_id=approval_id, approvedBy=approver.sub, role=approver.role,
                   toolName=approved.toolName, risk=approved.riskLevel, stage=approved.stage,
                   actorId=approved.actorId, sessionId=approved.sessionId, deploymentId=approved.deploymentId,
                   clientIp=ip, userAgent=agent, originMismatch=mismatch or None)
        return approved

    def reject(self, approval_id: str, *, origin: RequestOrigin | None, approver: Approver | None = None) -> Approval:
        """Frontend only; allowed for the requester or a user who could approve it (no rejection DoS)."""
        self._require_frontend("approval_denied", approval_id, origin, approver)
        by = approver or Approver(sub="", role="")
        current = self._get(approval_id)
        if current is None:
            raise NotFoundError("审批不存在。")
        allowed = ADMIN_ROLES if current.riskLevel == "DESTRUCTIVE" else OPERATOR_ROLES
        if not by.sub or (by.sub != current.actorId and by.role not in allowed):
            self._emit("approval_denied", approval_id=approval_id, reason="ROLE_INSUFFICIENT",
                       approvedBy=by.sub, role=by.role, risk=current.riskLevel)
            raise UnauthorizedError()
        rejected = self._transition(approval_id, REJECTED, approver=by, event="approval_reject")
        self._emit("approval_rejected", approval_id=approval_id, approvedBy=by.sub, toolName=rejected.toolName)
        return rejected

    # ── execution-time check ───────────────────────────────────────────────
    def verify_and_consume(self, approval_id: str, *, ctx, tool_name: str, args: dict, stage: str) -> Approval:
        actor, session = getattr(ctx, "actorId", ""), getattr(ctx, "sessionId", "")
        deployment = args.get("deploymentId") if isinstance(args, dict) else None
        base = {"toolName": tool_name, "stage": stage, "actorId": actor, "sessionId": session,
                "deploymentId": deployment if isinstance(deployment, str) else ""}
        if (not isinstance(approval_id, str) or not approval_id or not actor or not session
                or not isinstance(deployment, str) or not deployment):
            self._deny(approval_id if isinstance(approval_id, str) else "", NOT_FOUND, base)
        digest = arguments_hash(args)
        now = self._now()
        try:
            resp = self._table().update_item(
                Key={"approvalId": approval_id},
                UpdateExpression="SET #s = :used, usedAt = :usedAt",
                ConditionExpression=(
                    "#s = :approved AND expiresAt > :nowEpoch AND actorId = :actor AND sessionId = :session "
                    "AND deploymentId = :dep AND toolName = :tool AND argumentsHash = :hash AND #stage = :stage"),
                ExpressionAttributeNames={"#s": "status", "#stage": "stage"},
                ExpressionAttributeValues={
                    ":used": USED, ":usedAt": now.isoformat(), ":approved": APPROVED,
                    ":nowEpoch": int(now.timestamp()), ":actor": actor, ":session": session,
                    ":dep": deployment, ":tool": tool_name, ":hash": digest, ":stage": stage},
                ReturnValues="ALL_NEW")
        except ClientError as exc:
            if not _is_conditional_failure(exc):
                self._deny(approval_id, UNAVAILABLE, base)
            reason = self._classify(approval_id, actor, session, deployment, tool_name, digest, stage, now)
            self._deny(approval_id, reason, base)
        except Exception:  # noqa: BLE001 - fail closed on any storage problem
            self._deny(approval_id, UNAVAILABLE, base)
        approval = Approval.from_item(resp["Attributes"])
        self._emit("approval_consumed", approval_id=approval_id, **base, argumentsHash=digest)
        return approval

    def _classify(self, approval_id, actor, session, deployment, tool_name, digest, stage, now) -> str:
        try:
            current = self._get(approval_id)
        except Exception:  # noqa: BLE001
            return UNAVAILABLE
        if current is None:
            return NOT_FOUND
        if current.status == USED:
            return ALREADY_USED
        if current.status == REJECTED:
            return REJECTED_REASON
        if current.status == PENDING:
            return NOT_APPROVED if current.expiresAt > int(now.timestamp()) else EXPIRED_REASON
        if current.status == EXPIRED:
            return EXPIRED_REASON
        bound = (current.actorId, current.sessionId, current.deploymentId, current.toolName,
                 current.argumentsHash, current.stage)
        if bound != (actor, session, deployment, tool_name, digest, stage):
            return BINDING_MISMATCH
        if current.expiresAt <= int(now.timestamp()):
            return EXPIRED_REASON
        return BINDING_MISMATCH  # condition failed for a reason not visible in the re-read: deny

    def _deny(self, approval_id: str, reason: str, base: dict):
        self._emit("approval_denied", approval_id=approval_id, reason=reason, **base)
        raise UnauthorizedError(_DENIED_MESSAGE)
