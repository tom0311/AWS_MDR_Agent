"""CloudFormation service role for MDR stack deletion (Phase 5, user-approved scope)."""

from __future__ import annotations

import json

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.stacks.bootstrap_stack import BootstrapStack
from infra.stacks.cleanup_role import ROLE_NAME

READ_ONLY_WILDCARD_OK = {"cloudtrail:DescribeTrails", "logs:DescribeLogGroups"}
CONFIG_NO_RESOURCE_LEVEL = {"config:StopConfigurationRecorder", "config:DeleteConfigurationRecorder",
                            "config:DeleteDeliveryChannel", "config:DescribeConfigurationRecorders",
                            "config:DescribeConfigurationRecorderStatus", "config:DescribeDeliveryChannels",
                            "config:DescribeDeliveryChannelStatus"}


@pytest.fixture(scope="module")
def t(tmp_path_factory) -> Template:
    app = cdk.App(outdir=str(tmp_path_factory.mktemp("cdk")), context={"aws:cdk:bundling-stacks": []})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _role(t):
    (rid, role), = t.find_resources("AWS::IAM::Role", {"Properties": {"RoleName": ROLE_NAME}}).items()
    return rid, role["Properties"]


def test_trusts_only_cloudformation(t):
    _, p = _role(t)
    (st,) = p["AssumeRolePolicyDocument"]["Statement"]
    assert st["Principal"] == {"Service": "cloudformation.amazonaws.com"} and st["Action"] == "sts:AssumeRole"


def test_permissions_are_delete_scoped(t):
    _, p = _role(t)
    (pol,) = p["Policies"]
    for st in pol["PolicyDocument"]["Statement"]:
        acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
        assert st["Effect"] == "Allow"
        assert not any(a.endswith(":*") or a == "*" for a in acts), acts
        assert not any(a.split(":")[1].startswith(("Create", "Put", "Attach", "Update")) for a in acts), acts
        if st["Resource"] == "*":
            assert set(acts) <= READ_ONLY_WILDCARD_OK | CONFIG_NO_RESOURCE_LEVEL, acts
    text = json.dumps(pol)
    for name in ("trail/mdr-audit-trail", "mdr-cloudtrail-", "mdr-config-", "role/mdr-config-role",
                 "role/mdr-flow-logs-role", "role/MDR-CrossAccount-Role", "log-group:/mdr/vpc-flow-logs",
                 "budget/MDR-Monthly-Cost-Alert", ":mdr-security-alerts", "rule/mdr-*"):
        assert name in text, name
    assert "iam:PassRole" not in text


def test_destructive_tool_can_pass_only_this_role_to_cloudformation(t):
    rid, _ = _role(t)
    (fn,) = [f["Properties"] for f in t.find_resources("AWS::Lambda::Function").values()
             if f["Properties"].get("FunctionName") == "mdr-destructive-tools"]
    assert fn["Environment"]["Variables"]["CLEANUP_ROLE_ARN"] == {"Fn::GetAtt": [rid, "Arn"]}
    passes = [s for p in t.find_resources("AWS::IAM::Policy").values()
              for s in p["Properties"]["PolicyDocument"]["Statement"]
              if "iam:PassRole" in (s["Action"] if isinstance(s["Action"], list) else [s["Action"]])
              and rid in json.dumps(s["Resource"])]
    (st,) = passes  # exactly one grant of this role, to the destructive tool only
    assert st["Resource"] == {"Fn::GetAtt": [rid, "Arn"]}
    assert st["Condition"] == {"StringEquals": {"iam:PassedToService": "cloudformation.amazonaws.com"}}
    role_id = fn["Role"]["Fn::GetAtt"][0]
    owners = [p for p in t.find_resources("AWS::IAM::Policy").values()
              if st in p["Properties"]["PolicyDocument"]["Statement"]]
    assert all({"Ref": role_id} in p["Properties"]["Roles"] for p in owners)
