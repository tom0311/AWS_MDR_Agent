"""Tool catalog and strict Schemas (task 13.1; Requirements 8.1, 8.2, 8.4, 8.10)."""

from __future__ import annotations

import json

import pytest

from tools.catalog import CATALOG, TARGETS, mcp_tool_definitions, tools_for_target

READ = {"estimate_cleanup", "get_cleanup_job", "get_deployment_status", "check_prerequisites", "check_detection_status", "check_routing_status",
        "get_compliance_scores", "get_health_checks", "list_security_findings", "get_remediation_history",
        "get_stack_failure_summary", "estimate_plan_changes", "generate_delivery_report"}
CHANGE = {"initialize_target_account", "deploy_phase", "deploy_optional_control", "subscribe_notification_email",
          "send_test_notification", "retry_failed_deployment"}
DESTRUCTIVE = {"cleanup_mdr_resources", "delete_failed_stack", "reset_deployment_state",
               "enable_automatic_remediation"}
FORBIDDEN_FIELDS = {"service", "action", "operation", "arn", "roleArn", "url", "templateUrl", "templateBody",
                    "script", "command", "code", "boto3"}


def test_tool_sets_by_risk() -> None:
    by_risk = {r: {s.name for s in CATALOG.values() if s.risk == r} for r in TARGETS}
    assert by_risk == {"READ": READ, "CHANGE": CHANGE, "DESTRUCTIVE": DESTRUCTIVE}
    assert "generate_delivery_report" in READ  # D5


def test_targets_one_to_one() -> None:
    assert {s.target for s in CATALOG.values()} == set(TARGETS.values())
    for target in TARGETS.values():
        assert {s.risk for s in tools_for_target(target)} == {next(r for r, t in TARGETS.items() if t == target)}


def _all_properties(schema, prefix=""):
    for name, sub in (schema.get("properties") or {}).items():
        yield prefix + name, sub
        if sub.get("type") == "object":
            yield from _all_properties(sub, prefix + name + ".")


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_schema_strict(name) -> None:
    spec = CATALOG[name]
    s = spec.input_schema
    assert s["type"] == "object" and s["additionalProperties"] is False
    for path, sub in _all_properties(s):
        if sub.get("type") == "object":
            assert sub.get("additionalProperties") is False, path
        assert path.rsplit(".", 1)[-1] not in FORBIDDEN_FIELDS, path
        if sub.get("type") == "string":
            assert any(k in sub for k in ("enum", "pattern", "format")), f"{name}.{path} is free text"
    assert "deploymentId" in s["required"]


@pytest.mark.parametrize("name", sorted(CHANGE | DESTRUCTIVE))
def test_change_and_destructive_require_approval_fields(name) -> None:
    required = set(CATALOG[name].input_schema["required"])
    assert {"deploymentId", "idempotencyKey", "approvalId"} <= required
    assert ("confirmApprovalId" in required) == (name in DESTRUCTIVE)
    assert CATALOG[name].requires_approval_stages == (("PRIMARY", "CONFIRM") if name in DESTRUCTIVE else ("PRIMARY",))


@pytest.mark.parametrize("name", sorted(READ))
def test_read_tools_have_no_approval_fields(name) -> None:
    props = set(CATALOG[name].input_schema["properties"])
    assert not props & {"approvalId", "confirmApprovalId", "idempotencyKey"}


def test_mcp_definitions_serialisable() -> None:
    for target in TARGETS.values():
        defs = mcp_tool_definitions(target)
        assert defs and all({"name", "description", "inputSchema"} == set(d) for d in defs)
        json.dumps(defs)
