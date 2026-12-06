"""Approval_Service and DynamoDbApprovalVerifier (task 20.1, design §13)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import boto3
import pytest

from mdr_core.context import RequestContext
from mdr_core.errors import ConflictError, NotFoundError, UnauthorizedError, ValidationError
from tools.approval_service import (FRONTEND_CHANNEL, Approval, ApprovalService, Approver, RequestOrigin)
from tools.approvals import DynamoDbApprovalVerifier
from tools.audit import arguments_hash
from tools.identity import Identity

TABLE = "MDR-AgentApprovals"
T0 = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
DEP = "deploy-123456789012-us-east-1"
UI = RequestOrigin(FRONTEND_CHANNEL)
OPERATOR, ADMIN, VIEWER = Approver("op-1", "MdrOperator"), Approver("adm-1", "MdrAdmin"), Approver("v-1", "MdrViewer")
IDEM = "11111111-1111-4111-8111-111111111111"


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def factory():
    return boto3.resource("dynamodb", region_name="us-east-1")


def make_table():
    factory().create_table(
        TableName=TABLE, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "approvalId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "approvalId", "AttributeType": "S"}])


@pytest.fixture
def env(moto_aws):
    make_table()
    clock, records = Clock(), []
    svc = ApprovalService(factory, TABLE, clock=clock, audit=records.append)
    return svc, clock, records


def ctx(actor="alice", session="s-1"):
    return RequestContext(actorId=actor, sessionId=session)


def args(**kw):
    base = {"deploymentId": DEP, "phase": "p1", "idempotencyKey": IDEM}
    base.update(kw)
    return base


def pending(svc, tool="deploy_phase", risk="CHANGE", a=None, c=None, **kw):
    return svc.create_pending(ctx=c or ctx(), tool_name=tool, args=a or args(), risk=risk, **kw)


def status(approval_id):
    return factory().Table(TABLE).get_item(Key={"approvalId": approval_id})["Item"]["status"]


def reasons(records):
    return [r.get("reason") for r in records if r.get("reason")]


def consume(svc, approval, **over):
    kw = dict(ctx=ctx(), tool_name="deploy_phase", args=args(), stage="PRIMARY")
    kw.update(over)
    return svc.verify_and_consume(approval.approvalId, **kw)


# ── create ──────────────────────────────────────────────────────────────────

def test_create_pending_shape(env):
    svc, clock, records = env
    a = pending(svc)
    item = factory().Table(TABLE).get_item(Key={"approvalId": a.approvalId})["Item"]
    assert (item["status"], item["stage"], item["riskLevel"]) == ("PENDING", "PRIMARY", "CHANGE")
    assert (item["actorId"], item["sessionId"], item["deploymentId"]) == ("alice", "s-1", DEP)
    assert item["argumentsHash"] == arguments_hash(args())
    assert int(item["expiresAt"]) == int(T0.timestamp()) + 900
    assert "approvedBy" not in item
    assert records[0]["event"] == "approval_created"
    import re
    assert re.fullmatch(r"[A-Za-z0-9\-]{8,64}", a.approvalId)
    assert a.to_public()["status"] == "PENDING"


@pytest.mark.parametrize("kw", [
    {"tool_name": "nope", "risk": "CHANGE"},
    {"tool_name": "get_deployment_status", "risk": "READ"},
    {"tool_name": "deploy_phase", "risk": "DESTRUCTIVE"},
    {"tool_name": "deploy_phase", "risk": "CHANGE", "stage": "CONFIRM"},
    {"tool_name": "deploy_phase", "risk": "CHANGE", "stage": "BOGUS"},
])
def test_create_rejects_invalid(env, kw):
    svc, *_ = env
    with pytest.raises(ValidationError):
        svc.create_pending(ctx=ctx(), args=args(), **kw)


@pytest.mark.parametrize("c", [ctx(actor=""), ctx(session="")])
def test_create_requires_actor_and_session(env, c):
    with pytest.raises(ValidationError):
        pending(env[0], c=c)


def test_create_requires_deployment(env):
    with pytest.raises(ValidationError):
        pending(env[0], a={"phase": "p1"})


def destructive_args():
    return {"deploymentId": DEP, "idempotencyKey": IDEM}


def test_confirm_requires_approved_matching_parent(env):
    svc, *_ = env
    kw = dict(tool="cleanup_mdr_resources", risk="DESTRUCTIVE", a=destructive_args())
    primary = pending(svc, **kw)
    with pytest.raises(ValidationError):  # parent still PENDING
        pending(svc, stage="CONFIRM", parent_approval_id=primary.approvalId, **kw)
    with pytest.raises(ValidationError):  # no parent
        pending(svc, stage="CONFIRM", **kw)
    svc.approve(primary.approvalId, origin=UI, approver=ADMIN)
    with pytest.raises(ValidationError):  # other actor
        pending(svc, stage="CONFIRM", parent_approval_id=primary.approvalId, c=ctx(actor="bob"), **kw)
    with pytest.raises(ValidationError):  # other args
        pending(svc, stage="CONFIRM", parent_approval_id=primary.approvalId,
                tool="cleanup_mdr_resources", risk="DESTRUCTIVE", a={**destructive_args(), "x": 1})
    confirm = pending(svc, stage="CONFIRM", parent_approval_id=primary.approvalId, **kw)
    assert (confirm.stage, confirm.parentApprovalId) == ("CONFIRM", primary.approvalId)


# ── approve / reject ────────────────────────────────────────────────────────

def test_approve_success_and_approver_may_differ_from_actor(env):
    svc, clock, records = env
    a = pending(svc)
    clock.now = T0 + timedelta(seconds=5)
    done = svc.approve(a.approvalId, origin=UI, approver=OPERATOR)
    assert (done.status, done.approvedBy) == ("APPROVED", "op-1")
    assert done.actorId == "alice" and done.approvedAt
    assert status(a.approvalId) == "APPROVED"
    assert records[-1]["event"] == "approval_approved"


def test_approve_by_actor_allowed(env):
    svc, *_ = env
    a = pending(svc)
    assert svc.approve(a.approvalId, origin=UI, approver=Approver("alice", "MdrAdmin")).approvedBy == "alice"


@pytest.mark.parametrize("origin", [RequestOrigin("agent"), RequestOrigin(""), RequestOrigin("frontend"), None])
def test_agent_origin_rejected_state_unchanged(env, origin):
    svc, _, records = env
    a = pending(svc)
    with pytest.raises(UnauthorizedError):
        svc.approve(a.approvalId, origin=origin, approver=ADMIN)
    with pytest.raises(UnauthorizedError):
        svc.reject(a.approvalId, origin=origin, approver=ADMIN)
    assert status(a.approvalId) == "PENDING"
    assert reasons(records).count("AGENT_ORIGIN") == 2


def test_role_insufficient_change_viewer(env):
    svc, _, records = env
    a = pending(svc)
    with pytest.raises(UnauthorizedError):
        svc.approve(a.approvalId, origin=UI, approver=VIEWER)
    assert status(a.approvalId) == "PENDING"
    assert "ROLE_INSUFFICIENT" in reasons(records)


def test_role_insufficient_destructive_operator(env):
    svc, _, records = env
    a = pending(svc, tool="cleanup_mdr_resources", risk="DESTRUCTIVE", a=destructive_args())
    with pytest.raises(UnauthorizedError):
        svc.approve(a.approvalId, origin=UI, approver=OPERATOR)
    assert status(a.approvalId) == "PENDING"
    assert "ROLE_INSUFFICIENT" in reasons(records)
    assert svc.approve(a.approvalId, origin=UI, approver=ADMIN).status == "APPROVED"


def test_admin_may_approve_change(env):
    svc, *_ = env
    assert svc.approve(pending(svc).approvalId, origin=UI, approver=ADMIN).status == "APPROVED"


@pytest.mark.parametrize("final", ["APPROVED", "REJECTED", "USED"])
def test_approve_non_pending_conflict(env, final):
    svc, *_ = env
    a = pending(svc)
    if final == "REJECTED":
        svc.reject(a.approvalId, origin=UI, approver=OPERATOR)
    else:
        svc.approve(a.approvalId, origin=UI, approver=OPERATOR)
    if final == "USED":
        consume(svc, a)
    with pytest.raises(ConflictError):
        svc.approve(a.approvalId, origin=UI, approver=ADMIN)
    assert status(a.approvalId) == final


def test_approve_expired_conflict(env):
    svc, clock, _ = env
    a = pending(svc)
    clock.now = T0 + timedelta(seconds=901)
    with pytest.raises(ConflictError):
        svc.approve(a.approvalId, origin=UI, approver=OPERATOR)
    assert status(a.approvalId) == "PENDING"


def test_approve_missing_not_found(env):
    with pytest.raises(NotFoundError):
        env[0].approve("missing-approval", origin=UI, approver=ADMIN)


def test_confirm_phrase(env):
    svc, _, records = env
    kw = dict(tool="cleanup_mdr_resources", risk="DESTRUCTIVE", a=destructive_args())
    primary = pending(svc, **kw)
    svc.approve(primary.approvalId, origin=UI, approver=ADMIN)
    confirm = pending(svc, stage="CONFIRM", parent_approval_id=primary.approvalId, **kw)
    for phrase in (None, "", "DELETE", f"delete {DEP}", f"DELETE {DEP} "):
        with pytest.raises(ValidationError):
            svc.approve(confirm.approvalId, origin=UI, approver=ADMIN, confirmation_phrase=phrase)
    assert status(confirm.approvalId) == "PENDING"
    assert "CONFIRMATION_MISMATCH" in reasons(records)
    done = svc.approve(confirm.approvalId, origin=UI, approver=ADMIN, confirmation_phrase=f"DELETE {DEP}")
    assert done.status == "APPROVED"


def test_reject(env):
    svc, *_ = env
    a = pending(svc)
    assert svc.reject(a.approvalId, origin=UI, approver=OPERATOR).status == "REJECTED"
    with pytest.raises(ConflictError):
        svc.reject(a.approvalId, origin=UI, approver=OPERATOR)
    with pytest.raises(NotFoundError):
        svc.reject("missing-approval", origin=UI, approver=OPERATOR)


def test_reject_requires_requester_or_eligible_approver(env):
    svc, *_ = env
    a = pending(svc)  # requested by actor "alice"
    with pytest.raises(UnauthorizedError):
        svc.reject(a.approvalId, origin=UI, approver=VIEWER)
    with pytest.raises(UnauthorizedError):
        svc.reject(a.approvalId, origin=UI, approver=None)
    assert status(a.approvalId) == "PENDING"
    assert svc.reject(a.approvalId, origin=UI, approver=Approver("alice", "MdrViewer")).status == "REJECTED"


# ── verify_and_consume ──────────────────────────────────────────────────────

def approved(svc, **kw):
    a = pending(svc, **kw)
    svc.approve(a.approvalId, origin=UI, approver=OPERATOR)
    return a


def test_consume_success_ignores_approval_fields(env):
    svc, _, records = env
    a = approved(svc)
    used = consume(svc, a, args=args(approvalId="x" * 8, idempotencyKey="22222222-2222-4222-8222-222222222222"))
    assert used.status == "USED" and used.usedAt
    assert status(a.approvalId) == "USED"
    assert records[-1]["event"] == "approval_consumed"


def test_second_consume_already_used(env):
    svc, _, records = env
    a = approved(svc)
    consume(svc, a)
    with pytest.raises(UnauthorizedError):
        consume(svc, a)
    assert reasons(records)[-1] == "ALREADY_USED"


def test_consume_not_found(env):
    svc, _, records = env
    with pytest.raises(UnauthorizedError):
        svc.verify_and_consume("missing-approval", ctx=ctx(), tool_name="deploy_phase", args=args(), stage="PRIMARY")
    assert reasons(records) == ["NOT_FOUND"]


def test_consume_pending_and_rejected(env):
    svc, _, records = env
    p = pending(svc)
    with pytest.raises(UnauthorizedError):
        consume(svc, p)
    svc.reject(p.approvalId, origin=UI, approver=OPERATOR)
    with pytest.raises(UnauthorizedError):
        consume(svc, p)
    assert reasons(records)[-2:] == ["NOT_APPROVED", "REJECTED"]


def test_consume_expired(env):
    svc, clock, records = env
    a = approved(svc)
    clock.now = T0 + timedelta(seconds=900)  # expiresAt > now is false at the boundary
    with pytest.raises(UnauthorizedError):
        consume(svc, a)
    assert reasons(records)[-1] == "EXPIRED"
    assert status(a.approvalId) == "APPROVED"


@pytest.mark.parametrize("over", [
    {"ctx": ctx(actor="mallory")},
    {"ctx": ctx(session="s-2")},
    {"args": args(deploymentId="deploy-210987654321-us-east-1")},
    {"args": args(phase="p2")},
    {"args": args(phase="p1 ")},
    {"tool_name": "retry_failed_deployment"},
    {"stage": "CONFIRM"},
])
def test_consume_binding_mismatch(env, over):
    svc, _, records = env
    a = approved(svc)
    with pytest.raises(UnauthorizedError):
        consume(svc, a, **over)
    assert reasons(records)[-1] == "BINDING_MISMATCH"
    assert status(a.approvalId) == "APPROVED"
    consume(svc, a)  # the genuine call still works


def test_consume_fails_closed_on_storage_error(env):
    svc, _, records = env
    a = approved(svc)

    class Broken:
        def Table(self, name):  # noqa: N802
            raise RuntimeError("down")

    broken = ApprovalService(Broken, TABLE, clock=Clock(), audit=records.append)
    with pytest.raises(UnauthorizedError):
        consume(broken, a)
    assert reasons(records)[-1] == "UNAVAILABLE"
    assert status(a.approvalId) == "APPROVED"


def test_audit_default_writes_mdr_audit_logger(env, caplog):
    _, clock, _ = env
    svc = ApprovalService(factory, TABLE, clock=clock)
    with caplog.at_level(logging.INFO, logger="mdr.audit"):
        svc.create_pending(ctx=ctx(), tool_name="deploy_phase", args=args(), risk="CHANGE")
    assert "approval_created" in caplog.text


def test_custom_ttl(moto_aws):
    make_table()
    svc = ApprovalService(factory, TABLE, clock=Clock(), ttl_seconds=60, audit=lambda r: None)
    assert pending(svc).expiresAt == int(T0.timestamp()) + 60


# ── DynamoDbApprovalVerifier ────────────────────────────────────────────────

def test_verifier_change_and_destructive(env):
    svc, *_ = env
    v = DynamoDbApprovalVerifier(svc)
    ident = Identity("alice", "MdrOperator")
    a = approved(svc)
    tool_args = args(approvalId=a.approvalId)
    v.verify(tool_name="deploy_phase", args=tool_args, stages=("PRIMARY",), ctx=RequestContext(sessionId="s-1"),
             identity=ident)
    assert status(a.approvalId) == "USED"
    with pytest.raises(UnauthorizedError):
        v.verify(tool_name="deploy_phase", args=tool_args, stages=("PRIMARY",),
                 ctx=RequestContext(sessionId="s-1"), identity=ident)

    kw = dict(tool="cleanup_mdr_resources", risk="DESTRUCTIVE", a=destructive_args())
    p = pending(svc, **kw)
    svc.approve(p.approvalId, origin=UI, approver=ADMIN)
    c = pending(svc, stage="CONFIRM", parent_approval_id=p.approvalId, **kw)
    svc.approve(c.approvalId, origin=UI, approver=ADMIN, confirmation_phrase=f"DELETE {DEP}")
    d_args = {**destructive_args(), "approvalId": p.approvalId, "confirmApprovalId": c.approvalId}
    v.verify(tool_name="cleanup_mdr_resources", args=d_args, stages=("PRIMARY", "CONFIRM"),
             ctx=RequestContext(sessionId="s-1"), identity=ident)
    assert status(p.approvalId) == status(c.approvalId) == "USED"


def test_verifier_missing_ids_and_identity(env):
    svc, *_ = env
    v = DynamoDbApprovalVerifier(svc)
    a = approved(svc)
    rc = RequestContext(sessionId="s-1")
    with pytest.raises(UnauthorizedError):
        v.verify(tool_name="deploy_phase", args=args(), stages=("PRIMARY",), ctx=rc, identity=Identity("alice", "x"))
    with pytest.raises(UnauthorizedError):
        v.verify(tool_name="deploy_phase", args=args(approvalId=a.approvalId), stages=("PRIMARY",), ctx=rc,
                 identity=None)
    with pytest.raises(UnauthorizedError):  # CONFIRM id missing
        v.verify(tool_name="deploy_phase", args=args(approvalId=a.approvalId), stages=("PRIMARY", "CONFIRM"),
                 ctx=rc, identity=Identity("alice", "x"))
    assert status(a.approvalId) == "USED"  # PRIMARY was consumed before the missing CONFIRM id was seen


def test_verifier_wrong_actor_rejected(env):
    svc, *_ = env
    a = approved(svc)
    with pytest.raises(UnauthorizedError):
        DynamoDbApprovalVerifier(svc).verify(
            tool_name="deploy_phase", args=args(approvalId=a.approvalId), stages=("PRIMARY",),
            ctx=RequestContext(sessionId="s-1"), identity=Identity("mallory", "MdrAdmin"))
    assert status(a.approvalId) == "APPROVED"


def test_approval_from_item_roundtrip(env):
    svc, *_ = env
    a = pending(svc)
    assert svc._get(a.approvalId) == a
    assert isinstance(a, Approval)
