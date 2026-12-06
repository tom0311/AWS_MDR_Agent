"""Tool Lambda entry points (task 13.8; Requirements 8.6, 13.4)."""

from __future__ import annotations

import importlib
import logging
from types import SimpleNamespace

import pytest

from mdr_core import runtime as runtime_mod
from mdr_core.redaction import RedactingLogFilter

from .tool_helpers import CHG, DEP, tool_runtime

ENV = {"MDR_TOOL_ACCOUNT_ID": "123456789012", "ALLOWED_REGIONS": "us-east-1"}


def ctx(tool):
    return SimpleNamespace(client_context=SimpleNamespace(custom={"bedrockAgentCoreToolName": tool,
                                                                  "bedrockAgentCoreAwsRequestId": "gw-1"}),
                           aws_request_id="l-1")


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    rt = tool_runtime(tmp_path)
    rt.repo.update_phase(DEP, "p1", "done")
    runtime_mod.set_runtime(rt)
    yield monkeypatch
    runtime_mod.set_runtime(None)


def handler(target):
    return importlib.import_module(f"tools.{target}.handler").lambda_handler


def test_read_tool_with_test_identity(env) -> None:
    env.setenv("MDR_TOOL_TARGET", "mdr-read-tools")
    env.setenv("MDR_TOOL_TEST_IDENTITY", "u-1:MdrViewer")
    res = handler("read")({"deploymentId": DEP}, ctx("mdr-read-tools___get_deployment_status"))
    assert res["ok"] is True and res["result"]["phases"] == {"p1": "done"}


def test_default_identity_refuses_read(env) -> None:
    env.setenv("MDR_TOOL_TARGET", "mdr-read-tools")
    res = handler("read")({"deploymentId": DEP}, ctx("mdr-read-tools___get_deployment_status"))
    assert res["ok"] is False and res["error"]["code"] == "UNAUTHENTICATED"


def test_test_identity_ignored_inside_lambda(env) -> None:
    env.setenv("MDR_TOOL_TARGET", "mdr-read-tools")
    env.setenv("MDR_TOOL_TEST_IDENTITY", "u-1:MdrAdmin")
    env.setenv("AWS_LAMBDA_FUNCTION_NAME", "mdr-read-tools")
    res = handler("read")({"deploymentId": DEP}, ctx("mdr-read-tools___get_deployment_status"))
    assert res["error"]["code"] == "UNAUTHENTICATED"


def test_change_tool_denied_until_approvals(env) -> None:
    env.setenv("MDR_TOOL_TARGET", "mdr-change-tools")
    env.setenv("MDR_TOOL_TEST_IDENTITY", "u-1:MdrOperator")
    res = handler("change")({**CHG, "phase": "p1"}, ctx("mdr-change-tools___deploy_phase"))
    assert res["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.parametrize("lambda_target,configured,tool", [
    ("read", "mdr-read-tools", "mdr-destructive-tools___cleanup_mdr_resources"),
    ("read", "mdr-read-tools", "mdr-read-tools___cleanup_mdr_resources"),
    ("read", "mdr-change-tools", "mdr-read-tools___get_deployment_status"),
])
def test_cross_target_refused(env, lambda_target, configured, tool) -> None:
    env.setenv("MDR_TOOL_TARGET", configured)
    env.setenv("MDR_TOOL_TEST_IDENTITY", "u-1:MdrAdmin")
    res = handler(lambda_target)({"deploymentId": DEP}, ctx(tool))
    assert res["ok"] is False


def test_entry_configures_redaction(env) -> None:
    handler("read")
    assert all(any(isinstance(f, RedactingLogFilter) for f in h.filters) for h in logging.getLogger().handlers)
