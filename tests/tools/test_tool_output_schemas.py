"""Every tool's real handler result must satisfy its declared output schema (task 13.12 follow-up).

Each scenario runs the real handler through ``invoke_tool`` against moto, hand-written stubs or
MagicMock clients, then validates ``result`` with ``first_error(result, spec.output_schema)``.
Tools with several result shapes (e.g. ``deploy_phase``) have one scenario per shape.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError

from mdr_core.contract.validation import first_error
from mdr_core.services import compliance
from mdr_core.services.cleanup import CLEANUP_STACKS
from tests.unit.p2_stubs import StubGuardDuty, StubSecurityHub
from tests.unit.svc_helpers import make_runtime
from tools.catalog import CATALOG

from .tool_helpers import ALLOW, CHG, DEP, DST, call, tool_runtime

EMPTY_TEMPLATE = json.dumps({"Resources": {"T": {"Type": "AWS::SNS::Topic"}}})
TOPIC = "mdr-security-alerts"
SCENARIOS: list[tuple[str, str, object, dict]] = []  # (tool, id, factory(tmp_path) -> (args, rt), expected subset)


def scenario(tool, sid, expect=None):
    def deco(fn):
        SCENARIOS.append((tool, sid, fn, expect or {}))
        return fn
    return deco


def dep():
    return {"deploymentId": DEP}


def missing_stack(*a, **k):
    raise ClientError({"Error": {"Code": "ValidationError", "Message": "Stack with id x does not exist"}},
                      "DescribeStacks")


def cfn_with(statuses: dict[str, str], events=None):
    cfn = MagicMock()

    def describe(StackName):
        if StackName not in statuses:
            missing_stack()
        return {"Stacks": [{"StackId": f"id-{StackName}", "StackName": StackName,
                            "StackStatus": statuses[StackName]}]}

    cfn.describe_stacks.side_effect = describe
    cfn.describe_stack_events.return_value = {"StackEvents": events or []}
    return cfn


def moto_rt(tmp_path):
    return make_runtime(tmp_path)


# ---- READ ----

@scenario("get_deployment_status", "no_record", {"connected": False})
def _(tmp_path):
    return dep(), tool_runtime(tmp_path)


@scenario("get_deployment_status", "recorded", {"connected": True, "accountId": "123456789012"})
def _(tmp_path):
    rt = tool_runtime(tmp_path)
    rt.repo.create_deployment({"deploymentId": DEP, "accountId": "123456789012", "region": "us-east-1",
                               "externalId": "norvex-mdr-abcd1234-9012", "status": "connected",
                               "phases": {"p1": "done", "p2": "pending"}})
    return dep(), rt


@scenario("check_prerequisites", "empty_account")
def _(tmp_path):
    return dep(), moto_rt(tmp_path)


@scenario("check_prerequisites", "populated", {"iamAdmin": {"found": False}})
def _(tmp_path):
    iam = boto3.client("iam")
    iam.create_user(UserName="alice")
    boto3.client("ec2").create_vpc(CidrBlock="10.0.0.0/16")
    return dep(), moto_rt(tmp_path)


@scenario("check_prerequisites", "all_sub_checks_fail")
def _(tmp_path):
    boom = MagicMock()
    boom.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "Op")
    broken = MagicMock()
    for attr in ("get_account_summary", "get_paginator", "list_trails", "describe_configuration_recorders",
                 "describe_vpcs", "describe_budgets", "get_caller_identity", "get_public_access_block",
                 "get_ebs_encryption_by_default", "get_account_password_policy",
                 "describe_trusted_advisor_checks"):
        setattr(broken, attr, boom)
    rt = tool_runtime(tmp_path, iam=broken, cloudtrail=broken, config=broken, ec2=broken, budgets=broken,
                      sts=broken, s3control=broken, support=broken)
    return dep(), rt


@scenario("check_detection_status", "nothing_enabled", {"allReady": False})
def _(tmp_path):
    return dep(), moto_rt(tmp_path)


@scenario("check_detection_status", "enabled", {"guardduty": {"enabled": True}})
def _(tmp_path):
    boto3.client("guardduty").create_detector(Enable=True, FindingPublishingFrequency="FIFTEEN_MINUTES")
    boto3.client("securityhub").enable_security_hub(EnableDefaultStandards=True)
    return dep(), moto_rt(tmp_path)


@scenario("check_routing_status", "nothing_created", {"allReady": False})
def _(tmp_path):
    return dep(), moto_rt(tmp_path)


@scenario("check_routing_status", "topic_and_rules", {"snsTopic": {"exists": True}})
def _(tmp_path):
    arn = boto3.client("sns").create_topic(Name=TOPIC)["TopicArn"]
    boto3.client("sns").subscribe(TopicArn=arn, Protocol="email", Endpoint="a@example.com")
    ev = boto3.client("events")
    for name in ("mdr-high-severity-findings", "mdr-medium-severity-findings", "mdr-guardduty-high-findings"):
        ev.put_rule(Name=name, EventPattern=json.dumps({"source": ["aws.securityhub"]}), State="ENABLED")
    return dep(), moto_rt(tmp_path)


def sh_with_findings():
    sh = MagicMock()
    sh.get_findings.return_value = {"Findings": [
        {"Compliance": {"Status": "FAILED", "AssociatedStandards": [
            {"StandardsId": "standards/aws-foundational-security-best-practices/v/1.0.0"}]},
         "Workflow": {"Status": "NEW"}, "Severity": {"Label": "HIGH"}},
        {"Compliance": {"Status": "PASSED", "AssociatedStandards": [
            {"StandardsId": "standards/cis-aws-foundations-benchmark/v/1.2.0"}]},
         "Workflow": {"Status": "RESOLVED"}, "Severity": {"Label": "LOW"}}]}
    return sh


@scenario("get_compliance_scores", "scores", {"overallScore": 50})
def _(tmp_path):
    compliance.clear_cache()
    gd = MagicMock()
    gd.list_detectors.return_value = {"DetectorIds": ["d1"]}
    gd.get_detector.return_value = {"FindingPublishingFrequency": "FIFTEEN_MINUTES"}
    return dep(), tool_runtime(tmp_path, securityhub=sh_with_findings(), guardduty=gd, cloudtrail=MagicMock(),
                               config=MagicMock(), cloudformation=cfn_with({"mdr-asr-orchestrator": "CREATE_COMPLETE"}))


@scenario("get_compliance_scores", "no_findings_scores_null", {"overallScore": None})
def _(tmp_path):
    compliance.clear_cache()
    return dep(), moto_rt(tmp_path)


@scenario("get_compliance_scores", "security_hub_unavailable", {"overallScore": None})
def _(tmp_path):
    compliance.clear_cache()
    sh = MagicMock()
    sh.get_findings.side_effect = ClientError({"Error": {"Code": "InvalidAccessException", "Message": "x"}}, "G")
    return dep(), tool_runtime(tmp_path, securityhub=sh)


@scenario("get_health_checks", "empty_account", {"allPassed": False})
def _(tmp_path):
    return dep(), moto_rt(tmp_path)


@scenario("get_health_checks", "mostly_healthy")
def _(tmp_path):
    boto3.client("guardduty").create_detector(Enable=True, FindingPublishingFrequency="FIFTEEN_MINUTES")
    boto3.client("securityhub").enable_security_hub()
    return dep(), moto_rt(tmp_path)


def finding():
    return {"Id": "arn:aws:securityhub:us-east-1:123456789012:finding/1", "Title": "Bucket is public",
            "Severity": {"Label": "HIGH", "Normalized": 70}, "Description": "d" * 300,
            "Compliance": {"SecurityControlId": "S3.2", "AssociatedStandards": [{"StandardsId": "standards/x"}]},
            "Resources": [{"Id": "arn:aws:s3:::b", "Type": "AwsS3Bucket"}],
            "Remediation": {"Recommendation": {"Text": "Block it", "Url": "https://docs.aws.amazon.com/x"}}}


@scenario("list_security_findings", "with_findings", {"total": 1})
def _(tmp_path):
    sh = MagicMock()
    sh.get_findings.return_value = {"Findings": [finding()]}
    return dep(), tool_runtime(tmp_path, securityhub=sh)


@scenario("list_security_findings", "empty", {"total": 0})
def _(tmp_path):
    boto3.client("securityhub").enable_security_hub()
    return dep(), moto_rt(tmp_path)


@scenario("list_security_findings", "api_error", {"total": 0})
def _(tmp_path):
    sh = MagicMock()
    sh.get_findings.side_effect = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}}, "G")
    return dep(), tool_runtime(tmp_path, securityhub=sh)


@scenario("get_remediation_history", "no_state_machine", {"total": 0})
def _(tmp_path):
    return dep(), moto_rt(tmp_path)


@scenario("get_remediation_history", "with_executions", {"total": 2})
def _(tmp_path):
    sfn = MagicMock()
    sfn.get_paginator.return_value.paginate.return_value = [{"stateMachines": [
        {"name": "SO0111-SHARR-Orchestrator", "stateMachineArn": "arn:aws:states:us-east-1:123456789012:stateMachine:s"}]}]
    sfn.list_executions.return_value = {"executions": [
        {"name": "e1", "status": "SUCCEEDED", "executionArn": "arn:aws:states:us-east-1:123456789012:execution:s:e1",
         "startDate": datetime(2026, 1, 1, tzinfo=timezone.utc), "stopDate": datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)},
        {"name": "e2", "status": "RUNNING", "executionArn": "arn:aws:states:us-east-1:123456789012:execution:s:e2",
         "startDate": datetime(2026, 1, 2, tzinfo=timezone.utc)}]}
    sfn.describe_execution.return_value = {"input": json.dumps({"ControlId": "S3.2", "ResourceId": "b", "AccountId": "1"})}
    return dep(), tool_runtime(tmp_path, stepfunctions=sfn)


@scenario("generate_delivery_report", "sop", {"reportType": "sop"})
def _(tmp_path):
    return {**dep(), "reportType": "sop"}, tool_runtime(tmp_path)


def _report_rt(tmp_path):
    compliance.clear_cache()
    gd = MagicMock()
    gd.list_detectors.return_value = {"DetectorIds": []}
    return tool_runtime(tmp_path, securityhub=sh_with_findings(), guardduty=gd, cloudtrail=MagicMock(),
                        config=MagicMock(), cloudformation=cfn_with({}), events=MagicMock(), sns=MagicMock())


@scenario("generate_delivery_report", "acceptance", {"reportType": "acceptance"})
def _(tmp_path):
    return {**dep(), "reportType": "acceptance"}, moto_rt(tmp_path)


@scenario("generate_delivery_report", "baseline", {"reportType": "baseline"})
def _(tmp_path):
    return {**dep(), "reportType": "baseline"}, _report_rt(tmp_path)


@scenario("get_stack_failure_summary", "missing_stack", {"exists": False})
def _(tmp_path):
    return {**dep(), "stackName": "mdr-routing"}, tool_runtime(tmp_path, cloudformation=cfn_with({}))


@scenario("get_stack_failure_summary", "healthy", {"exists": True, "failed": False})
def _(tmp_path):
    return ({**dep(), "stackName": "mdr-routing"},
            tool_runtime(tmp_path, cloudformation=cfn_with({"mdr-routing": "CREATE_COMPLETE"})))


@scenario("get_stack_failure_summary", "failed", {"failed": True})
def _(tmp_path):
    events = [{"LogicalResourceId": "Topic", "ResourceStatus": "CREATE_FAILED", "ResourceStatusReason": "denied"}]
    return ({**dep(), "stackName": "mdr-routing"},
            tool_runtime(tmp_path, cloudformation=cfn_with({"mdr-routing": "ROLLBACK_COMPLETE"}, events)))


@scenario("estimate_plan_changes", "nothing_deployed")
def _(tmp_path):
    rt = tool_runtime(tmp_path, cloudformation=cfn_with({}), guardduty=StubGuardDuty(), securityhub=StubSecurityHub())
    return {**dep(), "params": {"fsbp": "true", "cis": "true"}}, rt


@scenario("estimate_plan_changes", "everything_present_no_params")
def _(tmp_path):
    cfn = cfn_with({"mdr-foundation": "CREATE_COMPLETE", "mdr-routing": "CREATE_IN_PROGRESS",
                    "mdr-asr-orchestrator": "ROLLBACK_COMPLETE"})
    rt = tool_runtime(tmp_path, cloudformation=cfn, guardduty=StubGuardDuty(detector="d1"),
                      securityhub=StubSecurityHub(enabled=True))
    return dep(), rt


# ---- CHANGE ----

@scenario("initialize_target_account", "new", {})
def _(tmp_path):
    return {**CHG, "accountId": "123456789012", "region": "us-east-1"}, tool_runtime(tmp_path)


@scenario("initialize_target_account", "recovered", {"recovered": True})
def _(tmp_path):
    rt = tool_runtime(tmp_path)
    assert call("initialize_target_account", {**CHG, "accountId": "123456789012", "region": "us-east-1"}, rt,
                approvals=ALLOW)["ok"]
    return {**CHG, "accountId": "123456789012", "region": "us-east-1"}, rt


@scenario("deploy_phase", "p2_direct", {"phase": "p2"})
def _(tmp_path):
    rt = tool_runtime(tmp_path, guardduty=StubGuardDuty(), securityhub=StubSecurityHub())
    return {**CHG, "phase": "p2", "params": {"guardduty_frequency": "15", "fsbp": "true"}}, rt


@scenario("deploy_phase", "p3_created", {"phase": "p3", "stackName": "mdr-routing"})
def _(tmp_path):
    return {**CHG, "phase": "p3"}, tool_runtime(tmp_path, cloudformation=cfn_with({}))


@scenario("deploy_phase", "p3_skipped", {"skipped": True})
def _(tmp_path):
    return ({**CHG, "phase": "p3"},
            tool_runtime(tmp_path, cloudformation=cfn_with({"mdr-routing": "CREATE_COMPLETE"})))


@scenario("deploy_phase", "p4_created", {"phase": "p4"})
def _(tmp_path):
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    return {**CHG, "phase": "p4"}, tool_runtime(tmp_path, cloudformation=cfn_with({}), logs=logs)


@scenario("deploy_phase", "step_functions_started", {"status": "running"})
def _(tmp_path):
    sfn = MagicMock()
    sfn.start_execution.return_value = {"executionArn": "arn:aws:states:us-east-1:123456789012:execution:m:e"}
    rt = tool_runtime(tmp_path, stepfunctions=sfn)
    rt.deploy_mode = "step_functions"
    rt.state_machine_arn = "arn:aws:states:us-east-1:123456789012:stateMachine:m"
    return {**CHG, "phase": "p3"}, rt


@scenario("deploy_optional_control", "ebs_encryption", {"status": "done"})
def _(tmp_path):
    return {**CHG, "item": "ebs_encryption"}, moto_rt(tmp_path)


@scenario("deploy_optional_control", "s3_public_block", {"status": "done"})
def _(tmp_path):
    return {**CHG, "item": "s3_public_block"}, moto_rt(tmp_path)


@scenario("subscribe_notification_email", "subscribed", {"success": True})
def _(tmp_path):
    boto3.client("sns").create_topic(Name=TOPIC)
    return {**CHG, "email": "secops@example.com"}, moto_rt(tmp_path)


@scenario("send_test_notification", "no_email_subscribers", {"emailSubscriptions": 0})
def _(tmp_path):
    boto3.client("sns").create_topic(Name=TOPIC)
    return dict(CHG), moto_rt(tmp_path)


@scenario("send_test_notification", "pending_subscription")
def _(tmp_path):
    arn = boto3.client("sns").create_topic(Name=TOPIC)["TopicArn"]
    boto3.client("sns").subscribe(TopicArn=arn, Protocol="email", Endpoint="a@example.com")
    return dict(CHG), moto_rt(tmp_path)


@scenario("retry_failed_deployment", "p3_retried", {"phase": "p3"})
def _(tmp_path):
    rt = tool_runtime(tmp_path, cloudformation=cfn_with({}))
    rt.repo.update_phase(DEP, "p3", "failed")
    return {**CHG, "phase": "p3"}, rt


# ---- DESTRUCTIVE ----

@scenario("cleanup_mdr_resources", "all_stacks_deleted", {"status": "COMPLETED", "remaining": []})
def _(tmp_path):
    cfn = boto3.client("cloudformation")
    for name in CLEANUP_STACKS:
        cfn.create_stack(StackName=name, TemplateBody=EMPTY_TEMPLATE)
    manifest = sorted(({"type": "cloudformation_stack", "id": n} for n in CLEANUP_STACKS), key=lambda e: e["id"])
    return {**DST, "manifest": manifest}, moto_rt(tmp_path)


@scenario("cleanup_mdr_resources", "nothing_to_delete", {"status": "COMPLETED"})
def _(tmp_path):
    return {**DST, "manifest": [{"type": "cloudformation_stack", "id": "mdr-routing"}]}, moto_rt(tmp_path)


@scenario("cleanup_mdr_resources", "stack_delete_error", {"status": "FAILED"})
def _(tmp_path):
    cfn = MagicMock()
    cfn.describe_stacks.side_effect = ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "D")
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    return ({**DST, "manifest": [{"type": "cloudformation_stack", "id": "mdr-routing"}]},
            tool_runtime(tmp_path, cloudformation=cfn, logs=logs))


@scenario("estimate_cleanup", "two_stacks", {"emptyBuckets": False})
def _(tmp_path):
    cfn = boto3.client("cloudformation")
    for name in ("mdr-foundation", "mdr-routing"):
        cfn.create_stack(StackName=name, TemplateBody=EMPTY_TEMPLATE)
    return dep(), moto_rt(tmp_path)


@scenario("get_cleanup_job", "completed", {"status": "COMPLETED"})
def _(tmp_path):
    rt = moto_rt(tmp_path)
    rt.repo.put_cleanup_job({"jobId": "destructive-11111111-2222-3333-4444-555555555555", "kind": "destructive",
                             "targetDeploymentId": DEP, "status": "COMPLETED", "manifest": [], "results": [],
                             "verifications": [], "attempts": 1, "remaining": []})
    return {**dep(), "jobId": "destructive-11111111-2222-3333-4444-555555555555"}, rt


@scenario("delete_failed_stack", "rollback_complete", {"status": "deleted"})
def _(tmp_path):
    cfn = cfn_with({"mdr-routing": "ROLLBACK_COMPLETE"})
    return {**DST, "stackName": "mdr-routing"}, tool_runtime(tmp_path, cloudformation=cfn)


@scenario("reset_deployment_state", "reset", {"deploymentId": DEP})
def _(tmp_path):
    rt = tool_runtime(tmp_path)
    rt.repo.update_phase(DEP, "p1", "done")
    return dict(DST), rt


# ---- tests ----

def ids():
    return [f"{t}-{sid}" for t, sid, _, _ in SCENARIOS]


@pytest.mark.parametrize(("tool", "sid", "factory", "expect"), SCENARIOS, ids=ids())
def test_real_result_matches_output_schema(moto_aws, tmp_path, tool, sid, factory, expect):
    args, rt = factory(tmp_path)
    res = call(tool, args, rt, approvals=ALLOW)
    assert res["ok"] is True, res
    result = res["result"]
    assert first_error(result, CATALOG[tool].output_schema) is None, (first_error(result, CATALOG[tool].output_schema), result)
    for key, want in expect.items():
        got = result[key]
        if isinstance(want, dict):
            assert {k: got[k] for k in want} == want, result
        else:
            assert got == want, result


def test_every_tool_with_a_result_has_a_scenario():
    covered = {t for t, *_ in SCENARIOS}
    assert set(CATALOG) - covered == {"enable_automatic_remediation"}


def test_enable_automatic_remediation_is_refused(tmp_path):
    """The handler has no success path yet (design 10.1), so there is no real result to validate."""
    res = call("enable_automatic_remediation", {**DST, "mode": "auto"}, tool_runtime(tmp_path), approvals=ALLOW)
    assert res["ok"] is False and res["error"]["code"] == "OPERATION_DISABLED"


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_output_schema_is_more_than_bare_object(name):
    schema = CATALOG[name].output_schema
    assert schema != {"type": "object"}
    assert schema.get("type") == "object"
    assert schema.get("required") or schema.get("properties")
    assert schema.get("additionalProperties") is not False


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_output_schema_rejects_result_missing_required_field(name):
    schema = CATALOG[name].output_schema
    for field in schema.get("required", []):
        assert first_error({k: None for k in schema["required"] if k != field}, schema) is not None
