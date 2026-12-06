"""Gateway call context and fail-closed identity (task 13.7; Requirements 8.5, 9.2)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from mdr_core.errors import NotFoundError, UnauthenticatedError
from tools.context import from_lambda
from tools.identity import StaticIdentityResolver, UnverifiedIdentityResolver, resolver_from_settings
from tools.settings import ToolSettings


def lambda_context(custom):
    return SimpleNamespace(client_context=SimpleNamespace(custom=custom), aws_request_id="lambda-req")


def test_parses_tool_and_nested_headers() -> None:
    call = from_lambda({"deploymentId": "deploy-123456789012-us-east-1"}, lambda_context({
        "bedrockAgentCoreToolName": "mdr-read-tools___check_prerequisites",
        "bedrockAgentCoreAwsRequestId": "gw-req-1",
        "bedrockAgentCorePropagatedHeaders": {"Authorization": "Bearer x", "X-Mdr-Session-Id": "s-1"},
    }), expected_target="mdr-read-tools")
    assert (call.target, call.tool) == ("mdr-read-tools", "check_prerequisites")
    assert call.ctx.requestId == "gw-req-1" and call.ctx.sessionId == "s-1"
    assert call.ctx.deploymentId == "deploy-123456789012-us-east-1"
    assert call.headers["authorization"] == "Bearer x"


def test_json_string_headers() -> None:
    call = from_lambda({}, lambda_context({"bedrockAgentCoreToolName": "mdr-read-tools___x",
                                           "bedrockAgentCorePropagatedHeaders": json.dumps({"x-mdr-session-id": "s"})}),
                       expected_target="mdr-read-tools")
    assert call.ctx.sessionId == "s" and call.ctx.requestId == "lambda-req"


@pytest.mark.parametrize("custom,target", [
    ({}, "mdr-read-tools"),
    ({"bedrockAgentCoreToolName": "check_prerequisites"}, "mdr-read-tools"),
    ({"bedrockAgentCoreToolName": "mdr-destructive-tools___cleanup_mdr_resources"}, "mdr-read-tools"),
    ({"bedrockAgentCoreToolName": "mdr-read-tools___x"}, ""),
])
def test_rejects_missing_or_foreign_target(custom, target) -> None:
    with pytest.raises(NotFoundError):
        from_lambda({}, lambda_context(custom), expected_target=target)


def test_no_client_context() -> None:
    with pytest.raises(NotFoundError):
        from_lambda({}, SimpleNamespace(client_context=None), expected_target="mdr-read-tools")


def test_default_identity_refuses() -> None:
    with pytest.raises(UnauthenticatedError):
        UnverifiedIdentityResolver().resolve({"authorization": "Bearer anything"})


def test_test_identity_only_outside_lambda() -> None:
    assert isinstance(resolver_from_settings(ToolSettings(test_identity="u:MdrAdmin")), StaticIdentityResolver)
    assert isinstance(resolver_from_settings(ToolSettings(test_identity="u:MdrAdmin", in_lambda=True)),
                      UnverifiedIdentityResolver)
    assert isinstance(resolver_from_settings(ToolSettings()), UnverifiedIdentityResolver)
    with pytest.raises(ValueError):
        StaticIdentityResolver("u:Root")
