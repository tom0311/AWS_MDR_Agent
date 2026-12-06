"""READ tools: get_stack_failure_summary and estimate_plan_changes (task 13.11)."""

from __future__ import annotations

from unittest.mock import MagicMock

from botocore.exceptions import ClientError

from tests.unit.p2_stubs import StubGuardDuty, StubSecurityHub

from .tool_helpers import DEP, call, tool_runtime

FAKE_KEY = "AKIAIOSFODNN7EXAMPLE"
WRITE_CFN = ("create_stack", "update_stack", "delete_stack", "execute_change_set", "create_change_set")


def _missing(*a, **k):
    raise ClientError({"Error": {"Code": "ValidationError", "Message": "Stack does not exist"}}, "DescribeStacks")


def cfn_with(statuses: dict[str, str], events=None):
    cfn = MagicMock()

    def describe(StackName):
        if StackName not in statuses:
            _missing()
        return {"Stacks": [{"StackId": f"id-{StackName}", "StackStatus": statuses[StackName]}]}

    cfn.describe_stacks.side_effect = describe
    cfn.describe_stack_events.return_value = {"StackEvents": events or []}
    return cfn


def assert_no_cfn_writes(cfn):
    for name in WRITE_CFN:
        assert not getattr(cfn, name).called, name


# ---- get_stack_failure_summary ----

def summary(tmp_path, cfn, stack="mdr-foundation"):
    rt = tool_runtime(tmp_path, cloudformation=cfn)
    return call("get_stack_failure_summary", {"deploymentId": DEP, "stackName": stack}, rt)


def test_summary_stack_missing(tmp_path):
    cfn = cfn_with({})
    out = summary(tmp_path, cfn)
    assert out["ok"] and out["result"]["exists"] is False
    assert out["result"]["failed"] is False and out["result"]["reason"] == ""
    assert_no_cfn_writes(cfn)


def test_summary_create_complete(tmp_path):
    out = summary(tmp_path, cfn_with({"mdr-foundation": "CREATE_COMPLETE"}))
    r = out["result"]
    assert r["exists"] and r["status"] == "CREATE_COMPLETE" and r["failed"] is False and r["reason"] == ""


def test_summary_rollback_reports_first_failed_event_redacted(tmp_path):
    events = [  # newest first, as CloudFormation returns them
        {"LogicalResourceId": "Later", "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "cancelled"},
        {"LogicalResourceId": "Topic", "ResourceStatus": "CREATE_FAILED",
         "ResourceStatusReason": f"Access denied for key {FAKE_KEY}"},
        {"LogicalResourceId": "Stack", "ResourceStatus": "CREATE_IN_PROGRESS"},
    ]
    cfn = cfn_with({"mdr-foundation": "ROLLBACK_COMPLETE"}, events)
    out = summary(tmp_path, cfn)
    r = out["result"]
    assert r["failed"] is True and r["status"] == "ROLLBACK_COMPLETE"
    assert r["reason"].startswith("Topic:")
    assert FAKE_KEY not in str(out)
    assert_no_cfn_writes(cfn)


def test_summary_rejects_non_mdr_stack(tmp_path):
    out = summary(tmp_path, cfn_with({}), stack="other-stack")
    assert out["ok"] is False and out["error"]["code"] == "VALIDATION_FAILED"


# ---- estimate_plan_changes ----

def estimate(tmp_path, cfn, gd, sh, params=None):
    rt = tool_runtime(tmp_path, cloudformation=cfn, guardduty=gd, securityhub=sh)
    args = {"deploymentId": DEP}
    if params is not None:
        args["params"] = params
    return call("estimate_plan_changes", args, rt)


def test_plan_stack_actions(tmp_path):
    cfn = cfn_with({"mdr-foundation": "CREATE_COMPLETE", "mdr-routing": "CREATE_IN_PROGRESS"})
    out = estimate(tmp_path, cfn, StubGuardDuty(), StubSecurityHub())
    plan = out["result"]["plan"]
    assert plan["p1"]["action"] == "skip" and plan["p1"]["currentStatus"] == "CREATE_COMPLETE"
    assert plan["p3"]["action"] == "wait"
    assert plan["p4"]["action"] == "create" and plan["p4"]["currentStatus"] == "NOT_FOUND"
    cfn2 = cfn_with({"mdr-foundation": "ROLLBACK_COMPLETE"})
    plan = estimate(tmp_path, cfn2, StubGuardDuty(), StubSecurityHub())["result"]["plan"]
    assert plan["p1"]["action"] == "recreate" and plan["p3"]["action"] == "create"


def test_plan_p2_create_when_nothing_enabled(tmp_path):
    comps = estimate(tmp_path, cfn_with({}), StubGuardDuty(), StubSecurityHub(),
                     {"fsbp": "true", "cis": "true"})["result"]["plan"]["p2"]["components"]
    by = {c["component"]: c for c in comps}
    assert by["guardduty"]["action"] == "create"
    assert by["securityhub"]["action"] == "create"
    assert by["standards"] == {"component": "standards", "action": "subscribe", "count": 2}


def test_plan_p2_update_and_skip(tmp_path):
    arn = "arn:aws:securityhub:us-east-1::standards/aws-foundational-security-best-practices/v/1.0.0"
    gd, sh = StubGuardDuty(detector="det-1"), StubSecurityHub(enabled=True, standards={arn})
    by = {c["component"]: c for c in estimate(tmp_path, cfn_with({}), gd, sh, {"fsbp": "true"})
          ["result"]["plan"]["p2"]["components"]}
    assert by["guardduty"]["action"] == "update"
    assert by["securityhub"]["action"] == "skip"
    assert by["standards"]["action"] == "skip" and by["standards"]["count"] == 0


def test_plan_no_standards_requested_has_no_standards_component(tmp_path):
    comps = estimate(tmp_path, cfn_with({}), StubGuardDuty(), StubSecurityHub())["result"]["plan"]["p2"]["components"]
    assert [c["component"] for c in comps] == ["guardduty", "securityhub"]


def test_plan_calls_no_write_api(tmp_path):
    cfn, gd, sh = cfn_with({}), StubGuardDuty(), StubSecurityHub()
    out = estimate(tmp_path, cfn, gd, sh, {"fsbp": "true"})
    assert out["ok"]
    assert_no_cfn_writes(cfn)
    assert "create_detector" not in gd.calls and "update_detector" not in gd.calls
    for w in ("enable_security_hub", "batch_enable_standards"):
        assert w not in sh.calls
    assert sh.enabled_batches == [] and sh.enabled is False and gd.detector is None
