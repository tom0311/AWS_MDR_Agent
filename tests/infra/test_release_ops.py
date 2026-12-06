"""Release phase parameter, mismatch alarm and dashboard IaC (task 24.4)."""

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


def test_parameter_starts_in_shadow(t):
    (param,) = t.find_resources("AWS::SSM::Parameter",
                                {"Properties": {"Name": "/mdr/release/current_release_phase"}}).values()
    assert json.loads(param["Properties"]["Value"]) == {"current_release_phase": "SHADOW", "gates": {}}


def test_runtime_reads_parameter_only(t):
    (rt,) = t.find_resources("AWS::BedrockAgentCore::Runtime").values()
    env = rt["Properties"]["EnvironmentVariables"]
    assert env["MDR_AGENT_RELEASE_PARAM"] == "/mdr/release/current_release_phase"
    role_id = rt["Properties"]["RoleArn"]["Fn::GetAtt"][0]
    ssm_actions = set()
    for p in t.find_resources("AWS::IAM::Policy").values():
        if {"Ref": role_id} in p["Properties"]["Roles"]:
            for s in p["Properties"]["PolicyDocument"]["Statement"]:
                acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
                ssm_actions |= {a for a in acts if a.startswith("ssm:")}
    assert ssm_actions and not any(a.startswith(("ssm:Put", "ssm:Delete", "ssm:Label")) for a in ssm_actions)


def test_mismatch_alarm_and_dashboard(t):
    alarms = [a["Properties"] for a in t.find_resources("AWS::CloudWatch::Alarm").values()
              if a["Properties"].get("Namespace") == "MDR/Release"]
    (alarm,) = alarms
    assert alarm["MetricName"] == "StageMismatch" and alarm["Threshold"] == 1
    (dash,) = t.find_resources("AWS::CloudWatch::Dashboard").values()
    assert dash["Properties"]["DashboardName"] == "MDR-Agent-Operations"
    body = json.dumps(dash["Properties"]["DashboardBody"])
    for needle in ("StageMismatch", "ApprovalBurst", "OriginMismatch", "approval_"):
        assert needle in body, needle
