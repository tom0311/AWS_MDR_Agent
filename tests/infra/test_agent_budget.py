"""Bedrock cost budget IaC (task 17.9, Req 10.12)."""

from __future__ import annotations

import json

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.stacks.agent_budget import AgentBudget
from infra.stacks.bootstrap_stack import BootstrapStack


def _synth(tmp_path, **ctx) -> Template:
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": [], "enableAgentCore": "true", **ctx})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _budget(t):
    (b,) = t.find_resources("AWS::Budgets::Budget").values()
    return b["Properties"]


def test_no_budget_without_agentcore(tmp_path):
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": []})
    Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard")).resource_count_is("AWS::Budgets::Budget", 0)


def test_monthly_cost_budget_on_bedrock_with_two_alerts(tmp_path):
    p = _budget(_synth(tmp_path))
    data = p["Budget"]
    assert data["BudgetType"] == "COST" and data["TimeUnit"] == "MONTHLY"
    assert data["BudgetLimit"] == {"Amount": 1000, "Unit": "USD"}
    assert "Amazon Bedrock" in data["CostFilters"]["Service"]
    kinds = {(n["Notification"]["NotificationType"], n["Notification"]["Threshold"]) for n in p["NotificationsWithSubscribers"]}
    assert kinds == {("ACTUAL", 80), ("FORECASTED", 100)}
    for n in p["NotificationsWithSubscribers"]:
        (sub,) = n["Subscribers"]
        assert sub["SubscriptionType"] == "SNS" and "Ref" in sub["Address"]


def test_context_overrides_amount_services_and_email(tmp_path):
    t = _synth(tmp_path, budgetMonthlyUsd="120", budgetServices="Amazon Bedrock, X (Amazon Bedrock Edition)",
               budgetAlertEmail="ops@example.com")
    data = _budget(t)["Budget"]
    assert data["BudgetLimit"]["Amount"] == 120
    assert data["CostFilters"]["Service"] == ["Amazon Bedrock", "X (Amazon Bedrock Edition)"]
    (sub,) = t.find_resources("AWS::SNS::Subscription").values()
    assert sub["Properties"]["Protocol"] == "email" and sub["Properties"]["Endpoint"] == "ops@example.com"


def test_topic_encrypted_with_rotating_cmk_and_only_budgets_publishes(tmp_path):
    t = _synth(tmp_path)
    (key_id, key), = t.find_resources("AWS::KMS::Key", {"Properties": {"Description": "MDR agent budget alert topic encryption"}}).items()
    assert key["Properties"]["EnableKeyRotation"] is True
    (topic,) = [r for r in t.find_resources("AWS::SNS::Topic").values()
                if r["Properties"].get("DisplayName") == "MDR agent Bedrock budget alerts"]
    assert topic["Properties"]["KmsMasterKeyId"] == {"Fn::GetAtt": [key_id, "Arn"]}
    (policy,) = t.find_resources("AWS::SNS::TopicPolicy").values()
    (st,) = policy["Properties"]["PolicyDocument"]["Statement"]
    assert st["Principal"] == {"Service": "budgets.amazonaws.com"} and st["Action"] == "sns:Publish"
    assert "aws:SourceAccount" in json.dumps(st["Condition"])
    budgets_kms = [s for s in key["Properties"]["KeyPolicy"]["Statement"]
                   if s.get("Principal") == {"Service": "budgets.amazonaws.com"}]
    assert budgets_kms and "aws:SourceAccount" in json.dumps(budgets_kms[0]["Condition"])


@pytest.mark.parametrize("kw", [{"monthly_usd": 0}, {"services": []}, {"services": [" "]}])
def test_invalid_config_rejected(kw):
    with pytest.raises(ValueError):
        AgentBudget(cdk.Stack(cdk.App(), "S"), "B", **kw)
