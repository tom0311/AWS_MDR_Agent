"""Property 15: 审批绑定校验 (task 20.3).

Validates: Requirements 11.2, 11.4, 12.3
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import boto3
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from mdr_core.context import RequestContext
from mdr_core.errors import UnauthorizedError
from tools.approval_service import FRONTEND_CHANNEL, ApprovalService, Approver, RequestOrigin

TABLE = "MDR-AgentApprovals"
T0 = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
DEP = "deploy-123456789012-us-east-1"
CHANGE_TOOLS = ["deploy_phase", "retry_failed_deployment", "initialize_target_account"]
IDENT = st.text(alphabet="abcdef0123456789-", min_size=1, max_size=12)


def factory():
    return boto3.resource("dynamodb", region_name="us-east-1")


@pytest.fixture
def svc_records(moto_aws):
    factory().create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                           KeySchema=[{"AttributeName": "approvalId", "KeyType": "HASH"}],
                           AttributeDefinitions=[{"AttributeName": "approvalId", "AttributeType": "S"}])
    records: list[dict] = []
    return ApprovalService(factory, TABLE, clock=lambda: T0, audit=records.append), records


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(field=st.sampled_from(["actor", "session", "deployment", "tool", "args"]), other=IDENT,
       tool=st.sampled_from(CHANGE_TOOLS), extra=st.text(max_size=8))
def test_any_binding_mutation_is_rejected(svc_records, field, other, tool, extra):
    svc, records = svc_records
    actor, session = "actor-" + uuid.uuid4().hex[:6], "session-" + uuid.uuid4().hex[:6]
    args = {"deploymentId": DEP, "note": extra}
    a = svc.create_pending(ctx=RequestContext(actorId=actor, sessionId=session), tool_name=tool, args=args,
                           risk="CHANGE")
    svc.approve(a.approvalId, origin=RequestOrigin(FRONTEND_CHANNEL), approver=Approver("op", "MdrOperator"))

    call = {"actor": actor, "session": session, "tool": tool, "args": dict(args)}
    if field == "actor":
        call["actor"] = actor + "x" + other
    elif field == "session":
        call["session"] = session + "x" + other
    elif field == "deployment":
        call["args"]["deploymentId"] = "deploy-" + "9" * 12 + "-eu-west-1"
    elif field == "tool":
        call["tool"] = next(t for t in CHANGE_TOOLS if t != tool)
    else:
        call["args"]["note"] = extra + "x"
    records.clear()
    with pytest.raises(UnauthorizedError):
        svc.verify_and_consume(a.approvalId, ctx=RequestContext(actorId=call["actor"], sessionId=call["session"]),
                               tool_name=call["tool"], args=call["args"], stage="PRIMARY")
    assert [r.get("reason") for r in records] == ["BINDING_MISMATCH"]
    item = factory().Table(TABLE).get_item(Key={"approvalId": a.approvalId})["Item"]
    assert item["status"] == "APPROVED" and "usedAt" not in item
