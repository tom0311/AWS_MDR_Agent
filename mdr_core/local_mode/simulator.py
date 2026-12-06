"""LOCAL_MODE simulator (Requirement 2.8).

Migrated from the ``local_*`` functions and inline LOCAL_MODE branches of the legacy
``dev_server.py``. Responses match ``tests/fixtures/local_mode_snapshots.json``.
State goes through the injected Repository; no function here touches AWS.

Two intentional differences from the legacy server:
- State is persisted through the Repository (``MDR_STATE_FILE``) instead of an
  in-memory dict that reset on restart.
- ``/report`` acceptance and baseline are built from the simulated health and
  compliance data. The legacy server imported the Compliance Lambda and called AWS
  even in LOCAL_MODE.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from ..errors import OperationDisabledError
from ..services import reports
from ..services.cleanup import CLEANUP_STACKS, summarize_job

TEMPLATE_URL = "https://norvex-mdr.s3.amazonaws.com/trust-role.yaml"
ROLE_NAME = "MDR-CrossAccount-Role"
EXTERNAL_ID_PREFIX = "norvex-mdr"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record(rt, query: dict) -> dict | None:
    dep_id = query.get("deploymentId", "")
    return rt.repo.get_deployment(dep_id) if dep_id else rt.repo.get_latest_deployment()


# ─── auth / status ──────────────────────────────────────────────────────────

def initialize_auth(op, rt) -> dict:
    account_id, region = op.body["accountId"], op.body["region"]
    external_id = f"{EXTERNAL_ID_PREFIX}-{uuid.uuid4().hex[:8]}-{account_id[-4:]}"
    deployment_id = f"deploy-{account_id}-{region}"
    rt.repo.put_deployment({
        "deploymentId": deployment_id,
        "accountId": account_id,
        "region": region,
        "externalId": external_id,
        "status": "authorizing",
        "phases": {p: "pending" for p in ("p1", "p2", "p3", "p4", "p5")},
    })
    return {
        "deploymentId": deployment_id,
        "externalId": external_id,
        "roleArn": f"arn:aws:iam::{account_id}:role/{ROLE_NAME}",
        "templateUrl": TEMPLATE_URL,
    }


def verify_connection(op, rt) -> dict:
    dep_id = op.body.get("deploymentId", "")
    if dep_id:
        item = rt.repo.get_deployment(dep_id) or {"deploymentId": dep_id}
        item["status"] = "connected"
        rt.repo.put_deployment(item)
    expiry = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    return {"connected": True, "roleArn": op.body["roleArn"], "expiration": expiry}


def deploy_phase(op, rt) -> dict:
    phase, dep_id = op.path_params["phase"], op.body["deploymentId"]
    rt.repo.update_phase(dep_id, phase, "running")
    rt.repo.update_phase(dep_id, phase, "done")
    return {"executionArn": f"arn:aws:states:local:000000000000:execution:local-{phase}", "phase": phase,
            "status": "done"}


def deploy_optional_item(op, rt) -> dict:
    return {"status": "done", "message": f"LOCAL_MODE: {op.body['item']} enabled"}


def get_status(op, rt) -> dict:
    phase = op.path_params["phase"]
    item = _record(rt, op.query)
    if not item:
        return {"phase": phase, "status": "pending"}
    return {
        "deploymentId": item["deploymentId"],
        "phase": phase,
        "status": (item.get("phases") or {}).get(phase, "pending"),
        "accountId": item.get("accountId", ""),
        "region": item.get("region", ""),
    }


def get_status_all(op, rt) -> dict:
    item = _record(rt, op.query)
    if not item:
        return {"phases": {}, "connected": False}
    return {
        "deploymentId": item["deploymentId"],
        "accountId": item.get("accountId", ""),
        "region": item.get("region", ""),
        "connected": item.get("status") == "connected",
        "phases": item.get("phases", {}),
    }


# ─── checks ─────────────────────────────────────────────────────────────────

def check_p1(op, rt) -> dict:
    return {
        "rootMfa": {"checked": True, "enabled": True, "detail": "已启用（模拟）"},
        "iamAdmin": {"checked": True, "found": True, "users": ["admin"], "detail": "找到 1 个管理员用户"},
        "cloudtrail": {"exists": True, "detail": "已配置（模拟）"},
        "config": {"exists": True, "detail": "已配置（模拟）"},
        "vpc_flow_logs": {
            "exists": True,
            "detail": "2/2 个 VPC 已覆盖（模拟）",
            "coverage": {
                "total": 2,
                "covered": 2,
                "vpcs": [
                    {"vpcId": "vpc-mock001", "name": "default", "covered": True},
                    {"vpcId": "vpc-mock002", "name": "production", "covered": True},
                ],
            },
        },
        "budgets": {"exists": True, "detail": "已配置（模拟）"},
        "allReady": True,
    }


def check_p2(op, rt) -> dict:
    return {
        "guardduty": {"enabled": False, "frequency": "", "detectorId": "", "detail": "LOCAL_MODE"},
        "securityhub": {"enabled": False, "detail": "LOCAL_MODE"},
        "standards": {"FSBP": False, "CIS": False, "PCI_DSS": False},
        "allReady": False,
    }


def check_p3(op, rt) -> dict:
    return {
        "snsTopic": {"exists": False, "arn": "", "detail": "LOCAL_MODE"},
        "subscriptions": {"count": 0, "confirmed": 0, "detail": "LOCAL_MODE"},
        "highSeverityRule": {"exists": False, "state": "", "detail": "LOCAL_MODE"},
        "mediumSeverityRule": {"exists": False, "state": "", "detail": "LOCAL_MODE"},
        "guarddutyRule": {"exists": False, "state": "", "detail": "LOCAL_MODE"},
        "allReady": False,
    }


# ─── compliance ─────────────────────────────────────────────────────────────

def _compliance() -> dict:
    return {
        "overallScore": 72,
        "standards": {"FSBP": 86, "CIS": 79, "PCI_DSS": 68},
        "severityDistribution": {"CRITICAL": 1, "HIGH": 3, "MEDIUM": 8, "LOW": 14, "INFORMATIONAL": 22},
        "timestamp": _now_iso(),
        "note": "LOCAL_MODE: simulated data",
    }


def _health() -> dict:
    names = [
        "GuardDuty 检测器运行中，发现频率 15 分钟",
        "Security Hub 已聚合发现并输出合规评分",
        "EventBridge 高/中危规则命中测试通过",
        "SNS 邮件 + Slack 告警送达确认",
        "ASR 修复堆栈部署成功，Playbook 已加载",
        "样本发现触发自动修复链路验证通过",
    ]
    checks = [{"name": n, "passed": True, "detail": "LOCAL_MODE"} for n in names]
    return {"checks": checks, "totalChecks": 6, "passedChecks": 6, "allPassed": True}


def get_compliance_scores(op, rt) -> dict:
    return _compliance()


def run_health_checks(op, rt) -> dict:
    return _health()


def list_findings(op, rt) -> dict:
    return {
        "findings": [
            {"id": "mock-1", "title": "S3 Bucket should have server-side encryption enabled", "severity": "HIGH",
             "severityNormalized": 70, "controlId": "S3.4",
             "standards": ["aws-foundational-security-best-practices/v/1.0.0"],
             "resourceId": "arn:aws:s3:::example-bucket", "resourceType": "AwsS3Bucket",
             "description": "This check ensures S3 buckets have encryption.",
             "remediation": "Enable default encryption on the bucket.", "remediationUrl": "", "consoleUrl": ""},
            {"id": "mock-2", "title": "CloudFormation stacks should have termination protection enabled",
             "severity": "MEDIUM", "severityNormalized": 40, "controlId": "CloudFormation.3",
             "standards": ["aws-foundational-security-best-practices/v/1.0.0"],
             "resourceId": "arn:aws:cloudformation:us-east-1:000000000000:stack/example",
             "resourceType": "AwsCloudFormationStack", "description": "Termination protection should be enabled.",
             "remediation": "Enable termination protection.", "remediationUrl": "", "consoleUrl": ""},
        ],
        "total": 2,
        "consoleLinks": {
            "findings": "https://us-east-1.console.aws.amazon.com/securityhub/home?region=us-east-1#/findings",
            "standards": "https://us-east-1.console.aws.amazon.com/securityhub/home?region=us-east-1#/standards",
            "controls": "https://us-east-1.console.aws.amazon.com/securityhub/home?region=us-east-1#/controls",
        },
        "region": "us-east-1",
    }


def get_remediation_history(op, rt) -> dict:
    return {
        "executions": [
            {"name": "mock-exec-001", "status": "SUCCEEDED", "startDate": "2026-07-20T10:30:00Z",
             "stopDate": "2026-07-20T10:30:12Z", "input": {"playbook": "S3.2", "resource": "arn:aws:s3:::example-bucket"}},
            {"name": "mock-exec-002", "status": "FAILED", "startDate": "2026-07-20T09:15:00Z",
             "stopDate": "2026-07-20T09:15:08Z", "input": {"playbook": "EC2.18", "resource": "sg-0123456789"}},
        ],
        "total": 2,
        "stateMachineArn": "arn:aws:states:us-east-1:000000000000:stateMachine:SO0111-SHARR-Orchestrator",
        "consoleUrl": "https://us-east-1.console.aws.amazon.com/states/home?region=us-east-1#/statemachines",
    }


def generate_report(op, rt) -> dict:
    return reports.generate_report(op.body.get("reportType", "acceptance"), health=_health, compliance=_compliance)


# ─── notifications ──────────────────────────────────────────────────────────

def subscribe_email(op, rt) -> dict:
    return {"success": True, "message": f"LOCAL_MODE: 模拟发送订阅确认邮件到 {op.body['email']}",
            "subscriptionArn": "pending confirmation"}


def send_test_notification(op, rt) -> dict:
    return {"success": True, "message": "LOCAL_MODE: 模拟发送测试告警", "messageId": "local-test-msg-001"}


# ─── cleanup ────────────────────────────────────────────────────────────────

def cleanup_preflight(op, rt) -> dict:
    return {"hasBucketsWithData": False, "buckets": []}


def start_cleanup(op, rt) -> dict:
    rt.repo.clear_deployments()
    rt.repo.put_cleanup_job({
        "inProgress": False,
        "done": True,
        "startTime": rt.now(),
        "results": [{"stack": s, "status": "deleted"} for s in CLEANUP_STACKS],
    })
    return {"started": True, "message": "LOCAL_MODE: 清理已完成"}


def cleanup_status(op, rt) -> dict:
    return summarize_job(rt.repo.get_cleanup_job(), rt.now())


def retry_cleanup(op, rt) -> dict:
    return {"started": True, "message": "LOCAL_MODE: nothing to retry"}


# Approvals need verified Cognito claims from API Gateway; LOCAL_MODE has none, so the
# approval routes are disabled rather than simulated (an always-approve stub would hide bugs).
def _approvals_disabled(op, rt) -> dict:
    raise OperationDisabledError("LOCAL_MODE 不支持审批（需要 API Gateway 的 Cognito 身份）。")


def create_approval(op, rt) -> dict:
    return _approvals_disabled(op, rt)


def get_approval(op, rt) -> dict:
    return _approvals_disabled(op, rt)


def approve_approval(op, rt) -> dict:
    return _approvals_disabled(op, rt)


def reject_approval(op, rt) -> dict:
    return _approvals_disabled(op, rt)


OPERATIONS: dict[str, Any] = {
    name: fn for name, fn in list(globals().items())
    if callable(fn) and not name.startswith("_") and name not in {"summarize_job", "datetime", "timedelta"}
    and getattr(fn, "__module__", None) == __name__
}
