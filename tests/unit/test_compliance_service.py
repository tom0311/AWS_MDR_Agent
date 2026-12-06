"""Compliance service (task 7.6; Requirements 2.1, 6.3)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from mdr_core.services import compliance

from .svc_helpers import FakeFactory, call, make_runtime

H = {n: getattr(compliance, n) for n in ("get_compliance_scores", "run_health_checks", "list_findings",
                                         "get_remediation_history")}
FSBP = "standards/aws-foundational-security-best-practices/v/1.0.0"
CIS = "standards/cis-aws-foundations-benchmark/v/1.4.0"


@pytest.fixture(autouse=True)
def _clear_cache():
    compliance.clear_cache()
    yield
    compliance.clear_cache()


def finding(status, standard, severity="HIGH", workflow="NEW"):
    return {"Compliance": {"Status": status, "AssociatedStandards": [{"StandardsId": standard}]},
            "Severity": {"Label": severity}, "Workflow": {"Status": workflow}}


def factory(**overrides):
    sh, gd, cfn, events, sns = MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock()
    ct, cfg, sfn = MagicMock(), MagicMock(), MagicMock()
    gd.list_detectors.return_value = {"DetectorIds": ["d1"]}
    gd.get_detector.return_value = {"Status": "ENABLED", "FindingPublishingFrequency": "FIFTEEN_MINUTES"}
    cfn.describe_stacks.return_value = {"Stacks": [{"StackStatus": "CREATE_COMPLETE"}]}
    events.list_rules.return_value = {"Rules": [{"State": "ENABLED"}, {"State": "ENABLED"}]}
    sns.get_paginator.return_value.paginate.return_value = [
        {"Topics": [{"TopicArn": "arn:aws:sns:us-east-1:123456789012:mdr-security-alerts"}]}]
    sns.list_subscriptions_by_topic.return_value = {"Subscriptions": [{"SubscriptionArn": "arn:aws:sns:x"}]}
    ct.list_trails.return_value = {"Trails": [{}]}
    cfg.describe_configuration_recorder_status.return_value = {"ConfigurationRecordersStatus": [{"recording": True}]}
    clients = dict(securityhub=sh, guardduty=gd, cloudformation=cfn, events=events, sns=sns, cloudtrail=ct,
                   config=cfg, stepfunctions=sfn)
    clients.update(overrides)
    return FakeFactory(**clients)


def test_scores_from_single_paginated_scan(tmp_path) -> None:
    f = factory()
    f.clients["securityhub"].get_findings.side_effect = [
        {"Findings": [finding("PASSED", f"arn:aws:securityhub:::{FSBP}"), finding("FAILED", f"arn::{FSBP}")],
         "NextToken": "t"},
        {"Findings": [finding("PASSED", f"arn::{CIS}", "LOW"), finding("PASSED", f"arn::{FSBP}", workflow="RESOLVED")]},
    ]
    body = call(make_runtime(tmp_path, aws=f), H, "GET", "/compliance").body
    assert body["standards"] == {"FSBP": 67, "CIS": 100, "PCI_DSS": None}
    assert body["overallScore"] == 84
    assert body["severityDistribution"]["HIGH"] == 2 and body["severityDistribution"]["LOW"] == 1
    assert body["metrics"] == {"dataSources": 4, "findingFrequency": "15 分", "asrStatus": "已部署"}
    assert f.clients["securityhub"].get_findings.call_count == 2


def test_scores_cached(tmp_path) -> None:
    f = factory()
    f.clients["securityhub"].get_findings.return_value = {"Findings": []}
    rt = make_runtime(tmp_path, aws=f)
    call(rt, H, "GET", "/compliance")
    call(rt, H, "GET", "/compliance")
    assert f.clients["securityhub"].get_findings.call_count == 1


def test_scores_when_hub_unavailable(tmp_path) -> None:
    f = factory()
    f.clients["securityhub"].get_findings.side_effect = ClientError(
        {"Error": {"Code": "InvalidAccessException", "Message": "not subscribed secret"}}, "GetFindings")
    body = call(make_runtime(tmp_path, aws=f), H, "GET", "/compliance").body
    assert body["overallScore"] is None and "secret" not in body["message"]
    assert "InvalidAccessException" in body["message"]


def test_health_all_pass(tmp_path) -> None:
    f = factory()
    f.clients["securityhub"].get_findings.return_value = {"Findings": [{}]}
    body = call(make_runtime(tmp_path, aws=f), H, "GET", "/health").body
    assert body["totalChecks"] == 6 and body["allPassed"] is True


def test_health_failures_have_codes(tmp_path) -> None:
    f = factory()
    f.clients["guardduty"].list_detectors.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "secret"}}, "ListDetectors")
    f.clients["securityhub"].get_findings.side_effect = ClientError(
        {"Error": {"Code": "InvalidAccessException", "Message": "x"}}, "GetFindings")
    body = call(make_runtime(tmp_path, aws=f), H, "GET", "/health").body
    assert body["checks"][0]["detail"] == "检查失败（AccessDeniedException）"
    assert body["checks"][1]["detail"] == "Security Hub 未启用"
    assert "secret" not in json.dumps(body, ensure_ascii=False)


def test_findings_shape(tmp_path) -> None:
    f = factory()
    f.clients["securityhub"].get_findings.return_value = {"Findings": [{
        "Id": "fid", "Title": "t", "Severity": {"Label": "HIGH", "Normalized": 70},
        "Compliance": {"SecurityControlId": "S3.4", "AssociatedStandards": [{"StandardsId": FSBP}]},
        "Resources": [{"Id": "arn:aws:s3:::b", "Type": "AwsS3Bucket"}], "Description": "d" * 300,
        "Remediation": {"Recommendation": {"Text": "fix", "Url": "https://docs"}}}]}
    rt = make_runtime(tmp_path, aws=f)
    rt.repo.update_phase("deploy-123456789012-eu-west-1", "p1", "done")
    body = call(rt, H, "GET", "/findings").body
    assert body["total"] == 1 and body["region"] == "eu-west-1"
    assert body["findings"][0]["controlId"] == "S3.4" and len(body["findings"][0]["description"]) == 200
    assert set(body["consoleLinks"]) == {"findings", "standards", "controls"}


def test_remediation_history(tmp_path) -> None:
    f = factory()
    sfn = f.clients["stepfunctions"]
    sfn.get_paginator.return_value.paginate.return_value = [{"stateMachines": [
        {"name": "other", "stateMachineArn": "arn:o"},
        {"name": "SO0111-SHARR-Orchestrator", "stateMachineArn": "arn:aws:states:us-east-1:1:stateMachine:SO0111"}]}]
    sfn.list_executions.return_value = {"executions": [{"name": "e1", "status": "SUCCEEDED", "executionArn": "arn:e1",
                                                        "startDate": datetime(2026, 1, 1, tzinfo=timezone.utc)}]}
    sfn.describe_execution.return_value = {"input": json.dumps({"ControlId": "S3.2", "ResourceId": "r"})}
    body = call(make_runtime(tmp_path, aws=f), H, "GET", "/remediation-history").body
    assert body["total"] == 1 and body["executions"][0]["input"]["playbook"] == "S3.2"
    assert body["executions"][0]["startDate"].startswith("2026-01-01") and body["executions"][0]["stopDate"] == ""


def test_remediation_history_no_state_machine(tmp_path) -> None:
    f = factory()
    f.clients["stepfunctions"].get_paginator.return_value.paginate.return_value = [{"stateMachines": []}]
    body = call(make_runtime(tmp_path, aws=f), H, "GET", "/remediation-history").body
    assert body["total"] == 0 and "Phase 4" in body["error"]
