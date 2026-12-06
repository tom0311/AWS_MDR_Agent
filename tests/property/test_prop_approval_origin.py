"""Property 17: approval origin and role decide the outcome; the Agent can never approve (task 20.6).

Validates: Requirements 11.5, 11.8, 11.9
"""

from __future__ import annotations

import boto3
from hypothesis import given, settings
from hypothesis import strategies as st
from moto import mock_aws

from mdr_core.context import RequestContext
from mdr_core.errors import UnauthorizedError
from tools.approval_service import FRONTEND_CHANNEL, ApprovalService, Approver, RequestOrigin

TABLE = "MDR-AgentApprovals"
DEP = "deploy-200226111370-us-east-1"
TOOLS = {"CHANGE": ("deploy_phase", {"deploymentId": DEP, "phase": "p1"}),
         "DESTRUCTIVE": ("reset_deployment_state", {"deploymentId": DEP})}
ALLOWED = {"CHANGE": {"MdrOperator", "MdrAdmin"}, "DESTRUCTIVE": {"MdrAdmin"}}

channels = st.one_of(st.just(FRONTEND_CHANNEL), st.just("agent"), st.just(""), st.none(),
                     st.text(max_size=30).filter(lambda c: c != FRONTEND_CHANNEL))
roles = st.one_of(st.sampled_from(["MdrViewer", "MdrOperator", "MdrAdmin", ""]), st.text(max_size=12))


@settings(max_examples=40, deadline=None)
@given(risk=st.sampled_from(sorted(TOOLS)), channel=channels, role=roles,
       approver_is_requester=st.booleans())
def test_only_frontend_origin_with_sufficient_role_approves(risk, channel, role, approver_is_requester):
    with mock_aws():
        res = boto3.resource("dynamodb", region_name="us-east-1")
        res.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                         KeySchema=[{"AttributeName": "approvalId", "KeyType": "HASH"}],
                         AttributeDefinitions=[{"AttributeName": "approvalId", "AttributeType": "S"}])
        svc = ApprovalService(lambda: boto3.resource("dynamodb", region_name="us-east-1"), TABLE,
                              audit=lambda record: record)
        tool, args = TOOLS[risk]
        pending = svc.create_pending(ctx=RequestContext(actorId="alice", sessionId="s" * 40), tool_name=tool,
                                     args=args, risk=risk)
        approver = Approver(sub="alice" if approver_is_requester else "bob", role=role)
        origin = RequestOrigin(channel) if channel is not None else None

        should_approve = channel == FRONTEND_CHANNEL and role in ALLOWED[risk]
        try:
            result = svc.approve(pending.approvalId, origin=origin, approver=approver)
            approved = True
        except UnauthorizedError:
            approved = False

        assert approved is should_approve
        status = svc.get(pending.approvalId).status
        assert status == ("APPROVED" if should_approve else "PENDING")
        if approved:
            assert result.approvedBy == approver.sub  # requester may approve their own request (D1)
