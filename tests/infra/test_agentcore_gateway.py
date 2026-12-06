"""AgentCore Gateway IaC (task 15.1): disabled by default."""

from __future__ import annotations

import json

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.stacks.bootstrap_stack import BootstrapStack
from tools.catalog import mcp_tool_definitions

TARGETS = ["mdr-read-tools", "mdr-change-tools", "mdr-destructive-tools"]


def _synth(tmp_path, context=None) -> Template:
    # Skip asset bundling (the Runtime asset pip-installs wheels); synth only.
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": [], **(context or {})})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def test_default_has_no_agentcore_resources(tmp_path):
    t = _synth(tmp_path)
    types = {r["Type"] for r in t.to_json()["Resources"].values()}
    assert not [x for x in types if x.startswith("AWS::BedrockAgentCore::")]


def test_enabled_creates_gateway_and_targets(tmp_path):
    t = _synth(tmp_path, {"enableAgentCore": "true"})
    t.resource_count_is("AWS::BedrockAgentCore::Gateway", 1)
    t.resource_count_is("AWS::BedrockAgentCore::GatewayTarget", 3)
    (gw,) = t.find_resources("AWS::BedrockAgentCore::Gateway").values()
    props = gw["Properties"]
    assert props["AuthorizerType"] == "CUSTOM_JWT"
    assert props["ProtocolType"] == "MCP"
    jwt = props["AuthorizerConfiguration"]["CustomJWTAuthorizer"]
    assert len(jwt["AllowedClients"]) == 1 and "DiscoveryUrl" in jwt

    targets = {x["Properties"]["Name"]: x["Properties"]
               for x in t.find_resources("AWS::BedrockAgentCore::GatewayTarget").values()}
    assert sorted(targets) == sorted(TARGETS)
    for name, p in targets.items():
        payload = p["TargetConfiguration"]["Mcp"]["Lambda"]["ToolSchema"]["InlinePayload"]
        assert [d["Name"] for d in payload] == [d["name"] for d in mcp_tool_definitions(name)]
        # Authorization is restricted on Targets (spike S3); the interceptor forwards it.
        assert p["MetadataConfiguration"]["AllowedRequestHeaders"] == ["x-mdr-session-id"]


def test_gateway_has_request_interceptor_and_enforcing_policy_engine(tmp_path):
    t = _synth(tmp_path, {"enableAgentCore": "true"})
    t.resource_count_is("AWS::BedrockAgentCore::PolicyEngine", 1)
    (gw,) = t.find_resources("AWS::BedrockAgentCore::Gateway").values()
    props = gw["Properties"]
    assert props["PolicyEngineConfiguration"]["Mode"] == "ENFORCE"
    (ic,) = props["InterceptorConfigurations"]
    assert ic["InterceptionPoints"] == ["REQUEST"]
    assert ic["InputConfiguration"]["PassRequestHeaders"] is True
    fn_id = ic["Interceptor"]["Lambda"]["Arn"]["Fn::GetAtt"][0]
    fn = t.to_json()["Resources"][fn_id]["Properties"]
    assert fn["Handler"] == "handler.lambda_handler" and fn["Runtime"] == "python3.13"


def _policies(t):
    out = {}
    for r in t.find_resources("AWS::BedrockAgentCore::Policy").values():
        st = r["Properties"]["Definition"]["Cedar"]["Statement"]
        out[r["Properties"]["Name"]] = st
    return out


def test_one_permit_per_tool_and_shadow_stage_by_default(tmp_path):
    from tools.catalog import CATALOG
    names = set(_policies(_synth(tmp_path, {"enableAgentCore": "true"})))
    assert names == {f"mdr_{n}" for n in CATALOG} | {"mdr_stage_change", "mdr_stage_destructive"}


def test_release_stage_context_selects_forbids(tmp_path):
    t = _synth(tmp_path / "a", {"enableAgentCore": "true", "releaseStage": "DESTRUCTIVE_OPERATIONS"})
    assert not [n for n in _policies(t) if n.startswith("mdr_stage_")]
    t = _synth(tmp_path / "b", {"enableAgentCore": "true", "releaseStage": "APPROVED_CHANGE"})
    assert [n for n in _policies(t) if n.startswith("mdr_stage_")] == ["mdr_stage_destructive"]


def test_policy_statements_use_real_gateway_arn_and_account_tokens(tmp_path):
    t = _synth(tmp_path, {"enableAgentCore": "true"})
    for name, st in _policies(t).items():
        text = json.dumps(st)
        assert "placeholder" not in text and "999999999999" not in text, name
        assert "GatewayArn" in text, name  # Fn::GetAtt on the Gateway
        if not name.startswith("mdr_stage_"):
            assert "AWS::AccountId" in text, name  # deploymentId scope uses the deploy account


def test_gateway_role_invokes_only_tool_functions(tmp_path):
    t = _synth(tmp_path, {"enableAgentCore": "true"})
    policies = t.find_resources("AWS::IAM::Policy")
    stmts = [s for p in policies.values() for s in p["Properties"]["PolicyDocument"]["Statement"]
             if s["Action"] == "lambda:InvokeFunction"]
    gateway = [s for s in stmts if isinstance(s["Resource"], list) and len(s["Resource"]) == 3]
    assert len(gateway) == 1
    arns = {r["Fn::GetAtt"][0] for r in gateway[0]["Resource"]}
    assert not any(a.startswith(("Orchestrator", "ApiHandler", "Compliance")) for a in arns)
