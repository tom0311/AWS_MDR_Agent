"""Cognito hardening (task 15.6; Req 9.2)."""

from __future__ import annotations

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.stacks.bootstrap_stack import BootstrapStack


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Template:
    app = cdk.App(outdir=str(tmp_path_factory.mktemp("cdk.out")), context={"aws:cdk:bundling-stacks": []})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _client(t):
    (client,) = t.find_resources("AWS::Cognito::UserPoolClient").values()
    return client["Properties"]


def test_no_implicit_flow_and_code_flow_enabled(template):
    c = _client(template)
    assert c["AllowedOAuthFlows"] == ["code"]
    assert c["AllowedOAuthFlowsUserPoolClient"] is True
    assert set(c["AllowedOAuthScopes"]) == {"openid", "email"}
    assert c["CallbackURLs"] and c["LogoutURLs"]


def test_public_client_without_secret(template):
    assert _client(template).get("GenerateSecret", False) is False


def test_no_user_password_auth(template):
    flows = _client(template)["ExplicitAuthFlows"]
    assert "ALLOW_USER_PASSWORD_AUTH" not in flows
    assert "ALLOW_USER_SRP_AUTH" in flows


def test_callback_url_uses_context(tmp_path):
    app = cdk.App(outdir=str(tmp_path), context={"aws:cdk:bundling-stacks": [],
                                                "frontendCallbackUrl": "https://app.example.com/cb"})
    t = Template.from_stack(BootstrapStack(app, "S"))
    assert _client(t)["CallbackURLs"] == ["https://app.example.com/cb"]


def test_three_groups(template):
    groups = {g["Properties"]["GroupName"] for g in template.find_resources("AWS::Cognito::UserPoolGroup").values()}
    assert groups == {"MdrViewer", "MdrOperator", "MdrAdmin"}


def test_pre_token_trigger_v2(template):
    (pool,) = template.find_resources("AWS::Cognito::UserPool").values()
    props = pool["Properties"]
    cfg = props["LambdaConfig"]["PreTokenGenerationConfig"]
    assert cfg["LambdaVersion"] == "V2_0"
    assert props["UserPoolTier"] in ("ESSENTIALS", "PLUS")
    handlers = [f["Properties"]["Handler"] for f in template.find_resources("AWS::Lambda::Function").values()]
    assert "lambdas.pre_token.handler.lambda_handler" in handlers
