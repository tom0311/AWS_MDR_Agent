"""Property 18: DESTRUCTIVE needs two independent approvals bound to the same arguments (task 22.3).

Validates: Requirements 12.2, 12.3, 12.4
"""

from __future__ import annotations

from types import SimpleNamespace

import boto3
from hypothesis import given, settings
from hypothesis import strategies as st
from moto import mock_aws

from mdr_core.context import RequestContext
from mdr_core.errors import UnauthorizedError, ValidationError
from tools.approval_service import FRONTEND_CHANNEL, ApprovalService, Approver, RequestOrigin
from tools.approvals import DynamoDbApprovalVerifier

TABLE = "MDR-AgentApprovals"
DEP = "deploy-200226111370-us-east-1"
UI, ADMIN = RequestOrigin(FRONTEND_CHANNEL), Approver("adm", "MdrAdmin")
CTX = RequestContext(actorId="alice", sessionId="s" * 40)
IDENTITY = SimpleNamespace(actor_id="alice", role="MdrAdmin")
M1 = [{"type": "cloudformation_stack", "id": "mdr-foundation"}]
M2 = [{"type": "cloudformation_stack", "id": "mdr-foundation"}, {"type": "cloudformation_stack", "id": "mdr-routing"}]
CLEAN = ("cleanup_mdr_resources", {"deploymentId": DEP, "manifest": M1})
RESET = ("reset_deployment_state", {"deploymentId": DEP})


def _svc():
    boto3.resource("dynamodb", region_name="us-east-1").create_table(
        TableName=TABLE, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "approvalId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "approvalId", "AttributeType": "S"}])
    return ApprovalService(lambda: boto3.resource("dynamodb", region_name="us-east-1"), TABLE,
                           audit=lambda r: r)


def _pair(svc, tool, args, *, approve_primary=True, create_confirm=True, approve_confirm=True):
    p = svc.create_pending(ctx=CTX, tool_name=tool, args=args, risk="DESTRUCTIVE")
    if approve_primary:
        svc.approve(p.approvalId, origin=UI, approver=ADMIN)
    c = None
    if create_confirm and approve_primary:
        c = svc.create_pending(ctx=CTX, tool_name=tool, args=args, risk="DESTRUCTIVE", stage="CONFIRM",
                               parent_approval_id=p.approvalId)
        if approve_confirm:
            svc.approve(c.approvalId, origin=UI, approver=ADMIN, confirmation_phrase=f"DELETE {DEP}")
    return p, c


@settings(max_examples=40, deadline=None)
@given(approve_primary=st.booleans(), create_confirm=st.booleans(), approve_confirm=st.booleans(),
       pair_tool=st.sampled_from(["clean", "reset"]), call_tool=st.sampled_from(["clean", "reset"]),
       call_manifest=st.sampled_from(["M1", "M2"]), confirm_ref=st.sampled_from(["confirm", "primary", "missing"]))
def test_execution_requires_both_approvals_of_the_same_tool_and_arguments(
        approve_primary, create_confirm, approve_confirm, pair_tool, call_tool, call_manifest, confirm_ref):
    with mock_aws():
        svc = _svc()
        tool, args = CLEAN if pair_tool == "clean" else RESET
        p, c = _pair(svc, tool, args, approve_primary=approve_primary, create_confirm=create_confirm,
                     approve_confirm=approve_confirm)

        name, call_args = CLEAN if call_tool == "clean" else RESET
        call_args = dict(call_args)
        if name == "cleanup_mdr_resources":
            call_args["manifest"] = M1 if call_manifest == "M1" else M2
        call_args["approvalId"] = p.approvalId
        call_args["confirmApprovalId"] = {"confirm": c.approvalId if c else "missing-confirm",
                                          "primary": p.approvalId, "missing": "missing-confirm"}[confirm_ref]
        call_args["idempotencyKey"] = "11111111-2222-3333-4444-555555555555"

        should_pass = (approve_primary and create_confirm and approve_confirm and confirm_ref == "confirm"
                       and pair_tool == call_tool and (name != "cleanup_mdr_resources" or call_manifest == "M1"))
        try:
            DynamoDbApprovalVerifier(svc).verify(tool_name=name, args=call_args, stages=("PRIMARY", "CONFIRM"),
                                                 ctx=CTX, identity=IDENTITY)
            passed = True
        except UnauthorizedError:
            passed = False
        assert passed is should_pass


def test_confirm_cannot_point_to_another_tools_primary():
    with mock_aws():
        svc = _svc()
        p, _ = _pair(svc, *RESET, create_confirm=False)
        try:
            svc.create_pending(ctx=CTX, tool_name=CLEAN[0], args=CLEAN[1], risk="DESTRUCTIVE", stage="CONFIRM",
                               parent_approval_id=p.approvalId)
        except ValidationError:
            return
        raise AssertionError("CONFIRM bound to another tool's PRIMARY was accepted")


def test_confirm_requires_phrase():
    with mock_aws():
        svc = _svc()
        p, _ = _pair(svc, *CLEAN, create_confirm=False)
        c = svc.create_pending(ctx=CTX, tool_name=CLEAN[0], args=CLEAN[1], risk="DESTRUCTIVE", stage="CONFIRM",
                               parent_approval_id=p.approvalId)
        for phrase in (None, "", "DELETE", f"delete {DEP}", f"DELETE {DEP} "):
            try:
                svc.approve(c.approvalId, origin=UI, approver=ADMIN, confirmation_phrase=phrase)
            except ValidationError:
                continue
            raise AssertionError(f"phrase {phrase!r} accepted")
