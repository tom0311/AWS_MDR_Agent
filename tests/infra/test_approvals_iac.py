"""Approvals table and tool Lambda permissions (tasks 20.1, 20.5, 20.7)."""

from __future__ import annotations

import json

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.stacks.bootstrap_stack import BootstrapStack


@pytest.fixture(scope="module")
def t(tmp_path_factory) -> Template:
    app = cdk.App(outdir=str(tmp_path_factory.mktemp("cdk")), context={"aws:cdk:bundling-stacks": [],
                                                                       "enableAgentCore": "true"})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _table_id(t):
    (tid,) = t.find_resources("AWS::DynamoDB::Table", {"Properties": {"TableName": "MDR-AgentApprovals"}})
    return tid


def _fn(t, name):
    (fid, fn), = t.find_resources("AWS::Lambda::Function", {"Properties": {"FunctionName": name}}).items()
    return fid, fn["Properties"]


def _role_actions_on_table(t, fn_props, table_id):
    role_id = fn_props["Role"]["Fn::GetAtt"][0]
    actions = set()
    for p in t.find_resources("AWS::IAM::Policy").values():
        if {"Ref": role_id} not in p["Properties"]["Roles"]:
            continue
        for s in p["Properties"]["PolicyDocument"]["Statement"]:
            if table_id in json.dumps(s["Resource"]):
                acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
                actions |= set(acts)
    return actions


def test_table_ttl_key_and_pitr(t):
    (props,) = [r["Properties"] for r in t.find_resources("AWS::DynamoDB::Table").values()
                if r["Properties"].get("TableName") == "MDR-AgentApprovals"]
    assert props["KeySchema"] == [{"AttributeName": "approvalId", "KeyType": "HASH"}]
    assert props["TimeToLiveSpecification"] == {"AttributeName": "expiresAt", "Enabled": True}
    assert props["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"] is True


@pytest.mark.parametrize("name", ["mdr-change-tools", "mdr-destructive-tools"])
def test_write_tools_can_only_consume(t, name):
    _, fn = _fn(t, name)
    assert fn["Environment"]["Variables"]["APPROVALS_TABLE_NAME"] == {"Ref": _table_id(t)}
    assert _role_actions_on_table(t, fn, _table_id(t)) == {"dynamodb:GetItem", "dynamodb:UpdateItem"}
    env = fn["Environment"]["Variables"]
    assert env["COGNITO_USER_POOL_ID"] and env["COGNITO_CLIENT_IDS"]


def test_read_tools_have_no_approval_access(t):
    _, fn = _fn(t, "mdr-read-tools")
    assert "APPROVALS_TABLE_NAME" not in fn["Environment"]["Variables"]
    assert _role_actions_on_table(t, fn, _table_id(t)) == set()


def test_runtime_role_has_no_approval_access(t):
    (rt,) = t.find_resources("AWS::BedrockAgentCore::Runtime").values()
    table_id = _table_id(t)
    assert _role_actions_on_table(t, {"Role": rt["Properties"]["RoleArn"]}, table_id) == set()


def _role_ids_of(t, *function_names):
    out = []
    for name in function_names:
        _, fn = _fn(t, name)
        out.append(fn["Role"]["Fn::GetAtt"][0])
    (rt,) = t.find_resources("AWS::BedrockAgentCore::Runtime").values()
    out.append(rt["Properties"]["RoleArn"]["Fn::GetAtt"][0])
    return out


def test_agent_side_roles_cannot_reach_approval_api(t):
    """Runtime and tool roles: no execute-api:Invoke, no invoke of the API Lambda (second layer, design §13)."""
    api_id, _ = _fn(t, "MDR-ApiHandler")
    for role_id in _role_ids_of(t, "mdr-read-tools", "mdr-change-tools", "mdr-destructive-tools"):
        for p in t.find_resources("AWS::IAM::Policy").values():
            if {"Ref": role_id} not in p["Properties"]["Roles"]:
                continue
            for s in p["Properties"]["PolicyDocument"]["Statement"]:
                acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
                assert not any(a.startswith("execute-api:") for a in acts), (role_id, acts)
                if any(a.startswith("lambda:Invoke") for a in acts):
                    assert api_id not in json.dumps(s["Resource"]), role_id


def test_api_lambda_can_create_read_and_transition(t):
    _, fn = _fn(t, "MDR-ApiHandler")
    assert fn["Environment"]["Variables"]["APPROVALS_TABLE_NAME"] == {"Ref": _table_id(t)}
    assert _role_actions_on_table(t, fn, _table_id(t)) == {"dynamodb:PutItem", "dynamodb:GetItem",
                                                           "dynamodb:UpdateItem"}


def test_approval_routes_require_cognito_authorizer(t):
    methods = [m["Properties"] for m in t.find_resources("AWS::ApiGateway::Method").values()
               if m["Properties"]["HttpMethod"] != "OPTIONS"]
    assert methods and all(m["AuthorizationType"] == "COGNITO_USER_POOLS" for m in methods)


def test_audit_alarms_on_api_log_group(t):
    (lg_id, lg), = t.find_resources("AWS::Logs::LogGroup", {"Properties": {"LogGroupName": "/mdr/api-handler"}}).items()
    assert lg["Properties"]["RetentionInDays"] == 365
    _, fn = _fn(t, "MDR-ApiHandler")
    assert fn["LoggingConfig"]["LogGroup"] == {"Ref": lg_id}
    filters = {f["Properties"]["MetricTransformations"][0]["MetricName"]: f["Properties"]
               for f in t.find_resources("AWS::Logs::MetricFilter").values()}
    assert filters["OriginMismatch"]["FilterPattern"] == '"originMismatch"'
    assert filters["ApprovalBurst"]["FilterPattern"] == '"approval_approved"'
    alarms = {a["Properties"]["MetricName"]: a["Properties"] for a in t.find_resources("AWS::CloudWatch::Alarm").values()
              if a["Properties"].get("Namespace") == "MDR/Approvals"}
    assert alarms["OriginMismatch"]["Threshold"] == 1 and alarms["ApprovalBurst"]["Threshold"] == 21
