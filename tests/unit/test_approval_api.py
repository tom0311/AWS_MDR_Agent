"""Approval API routes (task 20.5): identity from authorizer claims, origin from the adapter."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import boto3
import pytest

from mdr_core.http.apigw import to_http_request
from mdr_core.http.router import HttpRequest, dispatch
from mdr_core.services import OPERATIONS
from mdr_core.services import approvals as approvals_api

TABLE = "MDR-AgentApprovals"
DEP = "deploy-200226111370-us-east-1"
SESSION = "mdr-session-" + "a" * 36
RT = SimpleNamespace(settings=SimpleNamespace(local_mode=False))
ARGS = {"deploymentId": DEP, "phase": "p1", "idempotencyKey": "11111111-2222-3333-4444-555555555555",
        "approvalId": "placeholder-1"}


@pytest.fixture
def table(moto_aws, monkeypatch):
    monkeypatch.setenv("APPROVALS_TABLE_NAME", TABLE)
    approvals_api._service_for.cache_clear()
    boto3.resource("dynamodb", region_name="us-east-1").create_table(
        TableName=TABLE, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "approvalId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "approvalId", "AttributeType": "S"}])
    yield
    approvals_api._service_for.cache_clear()


def event(method, path, body=None, *, sub="alice", role="MdrOperator", ip="198.51.100.7", ua="Mozilla/5.0"):
    rc = {"requestId": "req-1", "identity": {"sourceIp": ip, "userAgent": ua}}
    if sub is not None:
        rc["authorizer"] = {"claims": {"sub": sub, "mdr_role": role, "token_use": "id"}}
    return {"httpMethod": method, "path": path, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body) if body is not None else None, "requestContext": rc}


def call(ev):
    resp = dispatch(to_http_request(ev), handlers=OPERATIONS, runtime=RT)
    return resp.status, resp.body


def create(tool="deploy_phase", args=None, **kw):
    status, body = call(event("POST", "/approvals", {"sessionId": SESSION, "toolName": tool,
                                                     "args": args or ARGS}, **kw))
    assert status == 201, body
    return body["approval"]


def status_of(approval_id):
    item = boto3.resource("dynamodb", region_name="us-east-1").Table(TABLE).get_item(
        Key={"approvalId": approval_id})["Item"]
    return item["status"]


def test_create_binds_requester_from_claims(table):
    a = create(sub="alice")
    assert a["actorId"] == "alice" and a["sessionId"] == SESSION and a["status"] == "PENDING"
    assert a["riskLevel"] == "CHANGE" and "clientIp" not in a and "userAgent" not in a


@pytest.mark.parametrize("extra", [{"actorId": "mallory"}, {"mdr_role": "MdrAdmin"}, {"riskLevel": "READ"}])
def test_identity_or_risk_fields_in_body_are_rejected(table, extra):
    status, body = call(event("POST", "/approvals", {"sessionId": SESSION, "toolName": "deploy_phase",
                                                     "args": ARGS, **extra}))
    assert status == 400 and body["code"] == "VALIDATION_FAILED"


def test_read_tool_cannot_be_approved(table):
    status, body = call(event("POST", "/approvals", {"sessionId": SESSION, "toolName": "get_deployment_status",
                                                     "args": {"deploymentId": DEP}}))
    assert status == 400


def test_operator_approves_change_and_other_user_may_approve(table):
    a = create(sub="alice")
    status, body = call(event("POST", f"/approvals/{a['approvalId']}/approve", {}, sub="bob", role="MdrOperator"))
    assert status == 200 and body["approval"]["status"] == "APPROVED" and body["approval"]["approvedBy"] == "bob"


def test_viewer_cannot_approve(table, caplog):
    a = create()
    with caplog.at_level(logging.INFO, logger="mdr.audit"):
        status, body = call(event("POST", f"/approvals/{a['approvalId']}/approve", {}, sub="v", role="MdrViewer"))
    assert status == 403 and body["code"] == "UNAUTHORIZED" and status_of(a["approvalId"]) == "PENDING"
    assert any('"ROLE_INSUFFICIENT"' in r.getMessage() for r in caplog.records)


def test_without_authorizer_claims_is_401(table):
    a = create()
    status, _ = call(event("POST", f"/approvals/{a['approvalId']}/approve", {}, sub=None))
    assert status == 401 and status_of(a["approvalId"]) == "PENDING"


def test_agent_channel_with_valid_claims_is_refused(table, caplog):
    """Any entry point other than the API Gateway adapter keeps channel="agent" (e.g. Dev_Server)."""
    a = create()
    req = HttpRequest(method="POST", path=f"/approvals/{a['approvalId']}/approve", body="{}",
                      claims={"sub": "bob", "mdr_role": "MdrAdmin"})
    assert req.channel == "agent"
    with caplog.at_level(logging.INFO, logger="mdr.audit"):
        resp = dispatch(req, handlers=OPERATIONS, runtime=RT)
    assert resp.status == 403 and status_of(a["approvalId"]) == "PENDING"
    assert any('"AGENT_ORIGIN"' in r.getMessage() for r in caplog.records)


def test_spoofed_channel_header_has_no_effect():
    ev = event("POST", "/approvals/abcdefgh-1/approve", {}, sub=None)
    ev["headers"]["X-Mdr-Channel"] = "frontend-approval-ui"
    assert to_http_request(ev).channel == "agent"


def test_second_approve_is_conflict(table):
    a = create()
    call(event("POST", f"/approvals/{a['approvalId']}/approve", {}))
    status, body = call(event("POST", f"/approvals/{a['approvalId']}/approve", {}))
    assert status == 409 and body["code"] == "CONFLICT"


def test_destructive_two_step_with_phrase(table):
    args = {"deploymentId": DEP, "idempotencyKey": "11111111-2222-3333-4444-555555555555",
            "approvalId": "x" * 8, "confirmApprovalId": "y" * 8}
    p = create("reset_deployment_state", args, role="MdrAdmin")
    assert call(event("POST", f"/approvals/{p['approvalId']}/approve", {}, sub="op", role="MdrOperator"))[0] == 403
    assert call(event("POST", f"/approvals/{p['approvalId']}/approve", {}, role="MdrAdmin"))[0] == 200
    status, body = call(event("POST", "/approvals", {"sessionId": SESSION, "toolName": "reset_deployment_state",
                                                     "args": args, "stage": "CONFIRM",
                                                     "parentApprovalId": p["approvalId"]}, role="MdrAdmin"))
    assert status == 201
    c = body["approval"]
    path = f"/approvals/{c['approvalId']}/approve"
    assert call(event("POST", path, {"confirmationPhrase": "DELETE wrong"}, role="MdrAdmin"))[0] == 400
    status, body = call(event("POST", path, {"confirmationPhrase": f"DELETE {DEP}"}, role="MdrAdmin"))
    assert status == 200 and body["approval"]["stage"] == "CONFIRM"


def test_get_limited_to_requester_or_eligible_approver(table):
    a = create(sub="alice")
    path = f"/approvals/{a['approvalId']}"
    assert call(event("GET", path, sub="alice", role="MdrViewer"))[0] == 200
    assert call(event("GET", path, sub="bob", role="MdrOperator"))[0] == 200
    assert call(event("GET", path, sub="eve", role="MdrViewer"))[0] == 403
    assert call(event("GET", "/approvals/missing-1", sub="alice"))[0] == 404


def test_reject_by_requester(table):
    a = create(sub="alice")
    status, body = call(event("POST", f"/approvals/{a['approvalId']}/reject", sub="alice", role="MdrViewer"))
    assert status == 200 and body["approval"]["status"] == "REJECTED"


def test_origin_mismatch_is_audited(table, caplog):
    a = create(ip="198.51.100.7", ua="Mozilla/5.0")
    with caplog.at_level(logging.INFO, logger="mdr.audit"):
        call(event("POST", f"/approvals/{a['approvalId']}/approve", {}, ip="203.0.113.9", ua="python-urllib/3.13"))
    (rec,) = [json.loads(r.getMessage()) for r in caplog.records if '"approval_approved"' in r.getMessage()]
    assert rec["originMismatch"] is True


def test_same_client_has_no_mismatch_flag(table, caplog):
    a = create()
    with caplog.at_level(logging.INFO, logger="mdr.audit"):
        call(event("POST", f"/approvals/{a['approvalId']}/approve", {}))
    (rec,) = [json.loads(r.getMessage()) for r in caplog.records if '"approval_approved"' in r.getMessage()]
    assert "originMismatch" not in rec


def test_no_table_configured_is_disabled(moto_aws, monkeypatch):
    monkeypatch.delenv("APPROVALS_TABLE_NAME", raising=False)
    status, body = call(event("POST", "/approvals", {"sessionId": SESSION, "toolName": "deploy_phase", "args": ARGS}))
    assert body["code"] == "OPERATION_DISABLED"


def test_local_mode_disables_approvals():
    rt = SimpleNamespace(settings=SimpleNamespace(local_mode=True))
    resp = dispatch(to_http_request(event("POST", "/approvals", {"sessionId": SESSION, "toolName": "deploy_phase",
                                                                  "args": ARGS})), handlers=OPERATIONS, runtime=rt)
    assert resp.body["code"] == "OPERATION_DISABLED"
