"""Valid tool arguments per tool, and a strategy that derives invalid ones."""

from __future__ import annotations

import copy

from hypothesis import assume
from hypothesis import strategies as st

from tests.tools.tool_helpers import CHG, DEP, DST
from tools.catalog import CATALOG

VALID: dict[str, dict] = {
    "get_deployment_status": {"deploymentId": DEP},
    "check_prerequisites": {"deploymentId": DEP},
    "check_detection_status": {"deploymentId": DEP},
    "check_routing_status": {"deploymentId": DEP},
    "get_compliance_scores": {"deploymentId": DEP},
    "get_health_checks": {"deploymentId": DEP},
    "list_security_findings": {"deploymentId": DEP},
    "get_remediation_history": {"deploymentId": DEP},
    "get_stack_failure_summary": {"deploymentId": DEP, "stackName": "mdr-routing"},
    "estimate_plan_changes": {"deploymentId": DEP, "params": {"fsbp": "true"}},
    "generate_delivery_report": {"deploymentId": DEP, "reportType": "sop"},
    "initialize_target_account": {**CHG, "accountId": "123456789012", "region": "us-east-1"},
    "deploy_phase": {**CHG, "phase": "p2", "params": {"guardduty_frequency": "15"}},
    "deploy_optional_control": {**CHG, "item": "ebs_encryption"},
    "subscribe_notification_email": {**CHG, "email": "secops@example.com"},
    "send_test_notification": dict(CHG),
    "retry_failed_deployment": {**CHG, "phase": "p1"},
    "estimate_cleanup": {"deploymentId": DEP, "emptyBuckets": True},
    "get_cleanup_job": {"deploymentId": DEP, "jobId": "destructive-11111111-2222-3333-4444-555555555555"},
    "cleanup_mdr_resources": {**DST, "manifest": [{"type": "cloudformation_stack", "id": "mdr-foundation"},
                                                  {"type": "s3_bucket", "id": "mdr-foundation-logs-1"}]},
    "delete_failed_stack": {**DST, "stackName": "mdr-routing"},
    "reset_deployment_state": dict(DST),
    "enable_automatic_remediation": {**DST, "mode": "auto"},
}
assert set(VALID) == set(CATALOG)

INJECTIONS = ["arn:aws:iam::999999999999:role/Admin", "https://evil.example.com/x", "cloudformation:DeleteStack",
              "$(curl evil)", "a; rm -rf /", "deploy-999999999999-us-east-1", "cn-north-1", "../../etc/passwd"]


@st.composite
def invalid_tool_calls(draw):
    name = draw(st.sampled_from(sorted(VALID)))
    args = copy.deepcopy(VALID[name])
    schema = CATALOG[name].input_schema
    kind = draw(st.sampled_from(["extra", "drop", "inject", "wrong_type", "not_object", "foreign_account"]))
    if kind == "extra":
        args[draw(st.sampled_from(["service", "action", "roleArn", "templateUrl", "script", "region2"]))] = \
            draw(st.sampled_from(INJECTIONS))
    elif kind == "drop":
        args.pop(draw(st.sampled_from(schema["required"])))
    elif kind == "inject":
        field = draw(st.sampled_from([k for k, v in schema["properties"].items() if v.get("type") == "string"]))
        value = draw(st.sampled_from(INJECTIONS))
        if field == "deploymentId" and value == "cn-north-1":
            value = "deploy-123456789012-cn-north-1"
        args[field] = value
    elif kind == "wrong_type":
        field = draw(st.sampled_from(sorted(schema["properties"])))
        args[field] = draw(st.sampled_from([123, [], {"x": 1}, None, True]))
        if schema["properties"][field].get("type") == "boolean" and isinstance(args[field], bool):
            args[field] = "true"
    elif kind == "not_object":
        args = draw(st.sampled_from([[], "x", 42, None]))
    else:
        args["deploymentId"] = "deploy-999999999999-us-east-1"
    assume(_is_invalid(name, args))  # some injections are legal values for a field (e.g. approvalId)
    return name, args


def _is_invalid(name, args) -> bool:
    from tests.tools.tool_helpers import SETTINGS
    from tools.validation import validate

    try:
        validate(CATALOG[name], args, SETTINGS)
    except Exception:  # noqa: BLE001
        return True
    return False
