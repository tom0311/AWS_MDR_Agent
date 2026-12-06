"""Tool execution pipeline, approval gate and audit (task 13.4; Requirements 8.5, 13.1, 13.4)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tools.audit import FIELDS, arguments_hash
from tools.catalog import CATALOG

from .tool_helpers import ALLOW, CHG, DEP, DST, UNVERIFIED, call, captured_audit, tool_runtime


@pytest.mark.parametrize("name", sorted(n for n, s in CATALOG.items() if s.risk == "CHANGE"))
def test_change_tools_denied_by_default(tmp_path, name) -> None:
    res = call(name, {**CHG, **_extra(name)}, tool_runtime(tmp_path))
    assert res["ok"] is False and res["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.parametrize("name", sorted(n for n, s in CATALOG.items() if s.risk == "DESTRUCTIVE"))
def test_destructive_tools_denied_by_default(tmp_path, name) -> None:
    res = call(name, {**DST, **_extra(name)}, tool_runtime(tmp_path))
    assert res["ok"] is False and res["error"]["code"] == "UNAUTHORIZED"


def _extra(name):
    return {"initialize_target_account": {"accountId": "123456789012", "region": "us-east-1"},
            "deploy_phase": {"phase": "p1"}, "retry_failed_deployment": {"phase": "p1"},
            "deploy_optional_control": {"item": "ebs_encryption"},
            "subscribe_notification_email": {"email": "a@example.com"},
            "delete_failed_stack": {"stackName": "mdr-routing"}, "enable_automatic_remediation": {"mode": "auto"},
            "cleanup_mdr_resources": {"manifest": [{"type": "cloudformation_stack", "id": "mdr-routing"}]},
            }.get(name, {})


def test_denied_change_does_not_reach_service(tmp_path) -> None:
    sfn = MagicMock()
    rt = tool_runtime(tmp_path, stepfunctions=sfn)
    call("deploy_phase", {**CHG, "phase": "p1"}, rt)
    sfn.start_execution.assert_not_called()
    assert rt.repo.get_deployment(DEP) is None


def test_read_tool_success(tmp_path) -> None:
    rt = tool_runtime(tmp_path)
    rt.repo.update_phase(DEP, "p1", "done")
    res = call("get_deployment_status", {"deploymentId": DEP}, rt)
    assert res == {"ok": True, "result": {"deploymentId": DEP, "accountId": "", "region": "", "externalId": "",
                                          "connected": False, "phases": {"p1": "done"}}}


def test_unverified_identity_refuses_read(tmp_path) -> None:
    res = call("get_deployment_status", {"deploymentId": DEP}, tool_runtime(tmp_path), identity=UNVERIFIED)
    assert res["error"]["code"] == "UNAUTHENTICATED"


def test_unknown_tool_and_wrong_target(tmp_path) -> None:
    rt = tool_runtime(tmp_path)
    assert call("rm_rf", {}, rt)["error"]["code"] == "NOT_FOUND"
    assert call("get_deployment_status", {"deploymentId": DEP}, rt, target="mdr-change-tools")["error"]["code"] \
        == "NOT_FOUND"


def test_handler_exception_becomes_envelope_and_result_is_redacted(tmp_path, monkeypatch) -> None:
    from tools.handlers import read

    monkeypatch.setattr(read, "get_deployment_status",
                        lambda a, rt, ctx: {"note": "key AKIAIOSFODNN7EXAMPLE", "Credentials": {"x": 1}})
    res = call("get_deployment_status", {"deploymentId": DEP}, tool_runtime(tmp_path))
    assert "AKIA" not in str(res) and res["result"]["Credentials"] == "[REDACTED]"
    monkeypatch.setattr(read, "get_deployment_status", lambda a, rt, ctx: 1 / 0)
    res = call("get_deployment_status", {"deploymentId": DEP}, tool_runtime(tmp_path))
    assert res["ok"] is False and res["error"]["code"] == "INTERNAL_ERROR" and "division" not in str(res)


@pytest.mark.parametrize("scenario", ["success", "schema", "semantic", "approval", "identity", "unknown"])
def test_exactly_one_audit_record(tmp_path, scenario) -> None:
    rt = tool_runtime(tmp_path)
    cases = {
        "success": ("get_deployment_status", {"deploymentId": DEP}, {}),
        "schema": ("get_deployment_status", {"deploymentId": DEP, "x": 1}, {}),
        "semantic": ("get_deployment_status", {"deploymentId": "deploy-999999999999-us-east-1"}, {}),
        "approval": ("deploy_phase", {**CHG, "phase": "p1"}, {}),
        "identity": ("get_deployment_status", {"deploymentId": DEP}, {"identity": UNVERIFIED}),
        "unknown": ("nope", {"deploymentId": DEP}, {}),
    }
    name, args, kw = cases[scenario]
    with captured_audit() as records:
        call(name, args, rt, **kw)
    assert len(records) == 1
    rec = records[0]
    assert set(rec) == set(FIELDS)
    assert rec["requestId"] == "req-1" and rec["sessionId"] == "sess-1" and rec["toolName"] == name
    assert rec["deploymentId"] == args.get("deploymentId", "")
    assert rec["argumentsHash"] == arguments_hash(args)
    assert rec["outcome"] == ("success" if scenario == "success" else
                              "denied" if scenario in ("semantic", "approval", "identity") else "error")
    assert rec["actorId"] == ("" if scenario in ("identity", "unknown") else "user-1")
    assert rec["approvalId"] == ("appr-12345678" if scenario == "approval" else "")


def test_arguments_hash_ignores_approval_fields_and_key_order() -> None:
    a = {"deploymentId": DEP, "phase": "p1", "approvalId": "x", "idempotencyKey": "k"}
    b = {"phase": "p1", "deploymentId": DEP, "approvalId": "y", "confirmApprovalId": "z"}
    assert arguments_hash(a) == arguments_hash(b)
    assert arguments_hash(a) != arguments_hash({**a, "phase": "p2"})


def test_allowed_change_reaches_handler(tmp_path) -> None:
    sfn = MagicMock()
    sfn.start_execution.return_value = {"executionArn": "arn:aws:states:us-east-1:1:execution:x"}
    rt = tool_runtime(tmp_path, stepfunctions=sfn)
    rt.deploy_mode, rt.state_machine_arn = "step_functions", "arn:sm"
    res = call("deploy_phase", {**CHG, "phase": "p1"}, rt, approvals=ALLOW)
    assert res["ok"] is True and res["result"]["status"] == "running"
