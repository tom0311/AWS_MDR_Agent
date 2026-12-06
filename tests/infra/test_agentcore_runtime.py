"""AgentCore Runtime IaC (tasks 17.1/17.2/17.9): JWT inbound, header allowlist, least-privilege role."""

from __future__ import annotations

import json

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.stacks.agentcore_runtime import MAIN_PY, SOURCE_PACKAGES
from infra.stacks.bootstrap_stack import BootstrapStack

ALLOWED_ACTIONS = {
    "logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams",
    "bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT",
    "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:ApplyGuardrail",
    "dynamodb:UpdateItem",
    "bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents",
    "ssm:DescribeParameters", "ssm:GetParameters", "ssm:GetParameter", "ssm:GetParameterHistory",  # release phase
    "s3:GetObject*", "s3:GetBucket*", "s3:List*",  # asset read grant
    "xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets",
    "cloudwatch:PutMetricData",
}


def _synth(tmp_path, **ctx) -> Template:
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": [], "enableAgentCore": "true", **ctx})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _runtime(t):
    (rt,) = t.find_resources("AWS::BedrockAgentCore::Runtime").values()
    return rt["Properties"]


def _role_statements(t, props):
    role_id = props["RoleArn"]["Fn::GetAtt"][0]
    out = []
    for p in t.find_resources("AWS::IAM::Policy").values():
        if {"Ref": role_id} in p["Properties"]["Roles"]:
            out += p["Properties"]["PolicyDocument"]["Statement"]
    return out


def test_runtime_default_off(tmp_path):
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": []})
    t = Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))
    t.resource_count_is("AWS::BedrockAgentCore::Runtime", 0)


def test_runtime_jwt_inbound_and_header_allowlist(tmp_path):
    p = _runtime(_synth(tmp_path))
    jwt = p["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    assert len(jwt["AllowedClients"]) == 1 and "DiscoveryUrl" in jwt
    assert p["RequestHeaderConfiguration"]["RequestHeaderAllowlist"] == ["Authorization", "X-Mdr-Session-Id"]
    code = p["AgentRuntimeArtifact"]["CodeConfiguration"]
    assert code["Runtime"] == "PYTHON_3_13" and code["EntryPoint"] == ["opentelemetry-instrument", "main.py"]
    assert p["ProtocolConfiguration"] == "HTTP"


def test_runtime_env_wires_gateway_cognito_stage_and_limits(tmp_path):
    env = _runtime(_synth(tmp_path, releaseStage="APPROVED_CHANGE"))["EnvironmentVariables"]
    assert env["MDR_AGENT_STAGE"] == "APPROVED_CHANGE"
    assert env["MDR_AGENT_MODEL_ID"] == "us.anthropic.claude-sonnet-4-6"
    assert "GatewayUrl" in json.dumps(env["MDR_AGENT_GATEWAY_URL"])
    for key in ("COGNITO_USER_POOL_ID", "COGNITO_CLIENT_IDS", "MDR_AGENT_USAGE_TABLE", "MDR_AGENT_MEMORY_ID"):
        assert env[key]


def test_runtime_role_has_no_aws_service_write_permissions(tmp_path):
    t = _synth(tmp_path)
    stmts = _role_statements(t, _runtime(t))
    actions = set()
    wildcard_ok = {"xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules",
                   "xray:GetSamplingTargets", "cloudwatch:PutMetricData"}  # AgentCore docs; no resource-level ARNs
    for s in stmts:
        acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        actions |= set(acts)
        assert s["Effect"] == "Allow"
        if s["Resource"] == "*":
            assert set(acts) <= wildcard_ok, acts
            if "cloudwatch:PutMetricData" in acts:
                assert s["Condition"] == {"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}
    assert actions <= ALLOWED_ACTIONS, actions - ALLOWED_ACTIONS
    assert not any(a.endswith(":*") or a == "*" for a in actions)


def test_model_permission_scoped_to_configured_model(tmp_path):
    t = _synth(tmp_path)
    (model,) = [s for s in _role_statements(t, _runtime(t)) if "bedrock:InvokeModel" in s["Action"]]
    text = json.dumps(model["Resource"])
    assert "inference-profile/us.anthropic.claude-sonnet-4-6" in text
    assert "foundation-model/anthropic.claude-sonnet-4-6" in text


def test_usage_table_ttl_and_only_update_item(tmp_path):
    t = _synth(tmp_path)
    (tbl,) = t.find_resources("AWS::DynamoDB::Table", {"Properties": {"TableName": "MDR-AgentUsage"}}).values()
    assert tbl["Properties"]["TimeToLiveSpecification"] == {"AttributeName": "expiresAt", "Enabled": True}
    assert tbl["Properties"]["KeySchema"] == [{"AttributeName": "pk", "KeyType": "HASH"}]
    dyn = [s for s in _role_statements(t, _runtime(t)) if "dynamodb" in json.dumps(s["Action"])]
    assert len(dyn) == 1 and dyn[0]["Action"] == "dynamodb:UpdateItem"


def test_bundle_main_starts_agent_app():
    assert "from agent.app import app" in MAIN_PY and "app.run()" in MAIN_PY
    assert set(SOURCE_PACKAGES) == {"agent", "mdr_core", "tools"}


def test_memory_short_term_only_and_role_scoped_to_it(tmp_path):
    t = _synth(tmp_path)
    (mem_id, mem), = t.find_resources("AWS::BedrockAgentCore::Memory").items()
    assert mem["Properties"]["EventExpiryDuration"] == 7
    assert not mem["Properties"].get("MemoryStrategies")  # no long-term extraction
    (st,) = [s for s in _role_statements(t, _runtime(t)) if "bedrock-agentcore:CreateEvent" in s["Action"]]
    assert st["Action"] == ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents"]
    assert st["Resource"] == {"Fn::GetAtt": [mem_id, "MemoryArn"]}
