"""Dev_Server routes == API Gateway routes == API_CONTRACT (task 10.4; Requirements 5.2, 5.3, 5.7)."""

from __future__ import annotations

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

import dev_server
from infra.stacks.bootstrap_stack import BootstrapStack
from mdr_core.config import Settings
from mdr_core.contract.api_contract import API_CONTRACT


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Template:
    app = cdk.App(outdir=str(tmp_path_factory.mktemp("cdk.out")), context={"aws:cdk:bundling-stacks": []})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def cdk_routes(template: Template) -> set[tuple[str, str]]:
    resources = template.find_resources("AWS::ApiGateway::Resource")
    root_ids = {k for k, v in template.find_resources("AWS::ApiGateway::RestApi").items()}

    def path_of(ref) -> str:
        if isinstance(ref, dict) and "Ref" in ref and ref["Ref"] in resources:
            res = resources[ref["Ref"]]["Properties"]
            return path_of(res["ParentId"]) + "/" + res["PathPart"]
        if isinstance(ref, dict) and "Fn::GetAtt" in ref and ref["Fn::GetAtt"][0] in root_ids:
            return ""
        raise AssertionError(f"unexpected parent {ref}")

    out = set()
    for method in template.find_resources("AWS::ApiGateway::Method").values():
        props = method["Properties"]
        if props["HttpMethod"] == "OPTIONS":
            continue
        out.add((props["HttpMethod"], path_of(props["ResourceId"]) or "/"))
    return out


def dev_routes(tmp_path) -> set[tuple[str, str]]:
    app = dev_server.create_app(Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")}))
    return {(m, r.path.removeprefix("/api")) for r in app.routes if hasattr(r, "methods") for m in r.methods
            if m != "HEAD"}


def test_three_route_sets_equal(template, tmp_path) -> None:
    contract = {(r.method, r.path) for r in API_CONTRACT}
    assert dev_routes(tmp_path) == contract
    assert cdk_routes(template) == contract


def test_every_route_has_cognito_authorizer(template) -> None:
    for method in template.find_resources("AWS::ApiGateway::Method").values():
        props = method["Properties"]
        if props["HttpMethod"] != "OPTIONS":
            assert props["AuthorizationType"] == "COGNITO_USER_POOLS"


def test_cors_not_wildcard(template) -> None:
    for method in template.find_resources("AWS::ApiGateway::Method").values():
        props = method["Properties"]
        if props["HttpMethod"] == "OPTIONS":
            params = props["Integration"]["IntegrationResponses"][0]["ResponseParameters"]
            assert params["method.response.header.Access-Control-Allow-Origin"] != "'*'"
