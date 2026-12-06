"""Agent Guardrail as code (task 17.7, Req 10.7): filters, PII, topics, tier, Runtime wiring."""

from __future__ import annotations

import json

import aws_cdk as cdk
from aws_cdk.assertions import Template

from infra.stacks.agent_guardrail import CONTENT_FILTERS, DENIED_TOPICS, GUARDRAIL_PROFILE_ID, PII_ENTITIES
from infra.stacks.bootstrap_stack import BootstrapStack


def _synth(tmp_path) -> Template:
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": [], "enableAgentCore": "true"})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _guardrail(t):
    (g,) = t.find_resources("AWS::Bedrock::Guardrail").values()
    return g["Properties"]


def test_config_constants_cover_requirements():
    pii = {e: (i, o) for e, i, o in PII_ENTITIES}
    for cred in ("AWS_ACCESS_KEY", "AWS_SECRET_KEY", "PASSWORD"):
        assert pii[cred] == ("BLOCK", "BLOCK")
    assert pii["EMAIL"][0] == "NONE"  # subscribe_notification_email takes an e-mail argument
    assert {t for t, _, _ in CONTENT_FILTERS} == {"HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT", "PROMPT_ATTACK"}
    assert ("PROMPT_ATTACK", "HIGH", "NONE") in CONTENT_FILTERS
    assert all(len(ex) >= 1 and len(d) <= 200 for _, d, ex in DENIED_TOPICS)


def test_guardrail_resource_standard_tier_with_profile(tmp_path):
    p = _guardrail(_synth(tmp_path))
    assert p["ContentPolicyConfig"]["ContentFiltersTierConfig"] == {"TierName": "STANDARD"}
    assert p["TopicPolicyConfig"]["TopicsTierConfig"] == {"TierName": "STANDARD"}
    assert GUARDRAIL_PROFILE_ID in json.dumps(p["CrossRegionConfig"])
    assert len(p["ContentPolicyConfig"]["FiltersConfig"]) == len(CONTENT_FILTERS)
    topics = {x["Name"]: x for x in p["TopicPolicyConfig"]["TopicsConfig"]}
    assert set(topics) == {n for n, _, _ in DENIED_TOPICS} and all(x["Type"] == "DENY" for x in topics.values())
    pii = {x["Type"]: x for x in p["SensitiveInformationPolicyConfig"]["PiiEntitiesConfig"]}
    assert pii["AWS_SECRET_KEY"]["InputAction"] == "BLOCK" and pii["AWS_SECRET_KEY"]["OutputAction"] == "BLOCK"
    assert pii["EMAIL"]["InputEnabled"] is False and pii["EMAIL"]["OutputAction"] == "ANONYMIZE"
    assert p["BlockedInputMessaging"] and p["BlockedOutputsMessaging"]


def test_runtime_gets_pinned_version_and_apply_permission(tmp_path):
    t = _synth(tmp_path)
    (gid,) = t.find_resources("AWS::Bedrock::Guardrail")
    (vid,) = t.find_resources("AWS::Bedrock::GuardrailVersion")
    (rt,) = t.find_resources("AWS::BedrockAgentCore::Runtime").values()
    env = rt["Properties"]["EnvironmentVariables"]
    assert env["MDR_AGENT_GUARDRAIL_ID"] == {"Fn::GetAtt": [gid, "GuardrailId"]}
    assert env["MDR_AGENT_GUARDRAIL_VERSION"] == {"Fn::GetAtt": [vid, "Version"]}
    stmts = [s for p in t.find_resources("AWS::IAM::Policy").values()
             for s in p["Properties"]["PolicyDocument"]["Statement"] if s["Action"] == "bedrock:ApplyGuardrail"]
    (st,) = stmts
    text = json.dumps(st["Resource"])
    assert f"guardrail-profile/{GUARDRAIL_PROFILE_ID}" in text and "GuardrailArn" in text
