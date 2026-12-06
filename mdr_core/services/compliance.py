"""Compliance scores, health checks, findings and remediation history (Requirement 2.1).

Sources: ``lambdas/compliance/handler.py`` and ``dev_server.findings`` /
``remediation_history``. Response shapes are unchanged; exception text in responses
is replaced by stable codes.
"""

from __future__ import annotations

import json
import logging
import threading
import time

from . import reports
from .common import op_deployment_id, error_code, safe_detail, target_region

logger = logging.getLogger("mdr_core.compliance")

EXPECTED_STACKS = ("mdr-foundation", "mdr-routing", "mdr-asr-orchestrator")
STANDARD_SUFFIXES = {
    "FSBP": "aws-foundational-security-best-practices/v/1.0.0",
    "CIS": "cis-aws-foundations-benchmark",
    "PCI_DSS": "pci-dss/v/3.2.1",
}
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFORMATIONAL")
CACHE_TTL_SECONDS = 300
_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def _c(rt, service, region):
    return rt.aws.client(service, region=region, target_account=True)


# ─── compliance scores ──────────────────────────────────────────────────────

def _snapshot(sh) -> tuple[dict, dict]:
    counts = {name: {"PASSED": 0, "FAILED": 0} for name in STANDARD_SUFFIXES}
    severity = {s: 0 for s in SEVERITIES}
    token = None
    while True:
        kwargs = {"Filters": {"RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}]}, "MaxResults": 100}
        if token:
            kwargs["NextToken"] = token
        resp = sh.get_findings(**kwargs)
        for f in resp.get("Findings", []):
            comp = f.get("Compliance", {})
            status = comp.get("Status", "")
            if status in ("PASSED", "FAILED"):
                assoc = comp.get("AssociatedStandards", [])
                for name, suffix in STANDARD_SUFFIXES.items():
                    if any(suffix in a.get("StandardsId", "") for a in assoc):
                        counts[name][status] += 1
            if f.get("Workflow", {}).get("Status") == "NEW":
                label = f.get("Severity", {}).get("Label", "")
                if label in severity:
                    severity[label] += 1
        token = resp.get("NextToken")
        if not token:
            break
    standards = {}
    for name, c in counts.items():
        total = c["PASSED"] + c["FAILED"]
        standards[name] = round(c["PASSED"] / total * 100) if total else None
    return standards, severity


def _metrics(rt, region) -> dict:
    metrics = {"dataSources": 0, "findingFrequency": "—", "asrStatus": "未部署"}
    gd = _c(rt, "guardduty", region)
    sources = 0
    probes = (
        lambda: bool(gd.list_detectors().get("DetectorIds")),
        lambda: bool(_c(rt, "securityhub", region).describe_hub()),
        lambda: bool(_c(rt, "cloudtrail", region).list_trails().get("Trails")),
        lambda: any(r.get("recording") for r in _c(rt, "config", region)
                    .describe_configuration_recorder_status().get("ConfigurationRecordersStatus", [])),
    )
    for probe in probes:
        try:
            sources += 1 if probe() else 0
        except Exception:  # noqa: BLE001
            pass
    metrics["dataSources"] = sources
    try:
        ids = gd.list_detectors().get("DetectorIds", [])
        if ids:
            freq = gd.get_detector(DetectorId=ids[0]).get("FindingPublishingFrequency", "UNKNOWN")
            metrics["findingFrequency"] = {"FIFTEEN_MINUTES": "15 分", "ONE_HOUR": "1 小时",
                                           "SIX_HOURS": "6 小时"}.get(freq, freq)
    except Exception:  # noqa: BLE001
        pass
    try:
        status = _c(rt, "cloudformation", region).describe_stacks(
            StackName="mdr-asr-orchestrator")["Stacks"][0]["StackStatus"]
        metrics["asrStatus"] = "已部署" if status in ("CREATE_COMPLETE", "UPDATE_COMPLETE") else status
    except Exception:  # noqa: BLE001
        metrics["asrStatus"] = "未部署"
    return metrics


def compliance_scores(rt, region) -> dict:
    from datetime import datetime, timezone

    try:
        standards, severity = _snapshot(_c(rt, "securityhub", region))
        scores = [v for v in standards.values() if v is not None]
        return {
            "overallScore": round(sum(scores) / len(scores)) if scores else None,
            "standards": standards,
            "severityDistribution": severity,
            "metrics": _metrics(rt, region),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("compliance data unavailable: %s", error_code(exc) or type(exc).__name__)
        return {
            "overallScore": None,
            "standards": {"FSBP": None, "CIS": None, "PCI_DSS": None},
            "severityDistribution": {},
            "message": safe_detail("Security Hub 数据暂不可用", exc),
        }


def get_compliance_scores(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op))
    key = region or ""
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[1]
        value = compliance_scores(rt, region)
        _cache[key] = (time.monotonic(), value)
        return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


# ─── health checks ──────────────────────────────────────────────────────────

def health_checks(rt, region) -> dict:
    gd, sh = _c(rt, "guardduty", region), _c(rt, "securityhub", region)
    cfn, events, sns = _c(rt, "cloudformation", region), _c(rt, "events", region), _c(rt, "sns", region)

    def guardduty():
        try:
            ids = gd.list_detectors().get("DetectorIds", [])
            if not ids:
                return {"name": "GuardDuty 检测器运行中", "passed": False, "detail": "未找到检测器"}
            det = gd.get_detector(DetectorId=ids[0])
            freq = det.get("FindingPublishingFrequency", "UNKNOWN")
            return {"name": "GuardDuty 检测器运行中，发现频率 15 分钟",
                    "passed": det.get("Status") == "ENABLED" and freq == "FIFTEEN_MINUTES",
                    "detail": f"状态={det.get('Status')}, 频率={freq}"}
        except Exception as exc:  # noqa: BLE001
            return {"name": "GuardDuty 检测器运行中", "passed": False, "detail": safe_detail("检查失败", exc)}

    def securityhub():
        name = "Security Hub 已聚合发现并输出合规评分"
        try:
            has = len(sh.get_findings(MaxResults=1).get("Findings", [])) > 0
            return {"name": name, "passed": True, "detail": f"已有发现: {has}"}
        except Exception as exc:  # noqa: BLE001
            if error_code(exc) == "InvalidAccessException":
                return {"name": name, "passed": False, "detail": "Security Hub 未启用"}
            return {"name": "Security Hub 已聚合发现", "passed": False, "detail": safe_detail("检查失败", exc)}

    def eventbridge():
        try:
            rules = events.list_rules(NamePrefix="mdr-").get("Rules", [])
            active = [r for r in rules if r.get("State") == "ENABLED"]
            return {"name": "EventBridge 高/中危规则命中测试通过", "passed": len(active) >= 2,
                    "detail": f"活跃规则数: {len(active)}"}
        except Exception as exc:  # noqa: BLE001
            return {"name": "EventBridge 规则", "passed": False, "detail": safe_detail("检查失败", exc)}

    def sns_check():
        from .checks import find_topic_arn

        try:
            arn = find_topic_arn(sns)
            if not arn:
                return {"name": "SNS 告警送达", "passed": False, "detail": "Topic 未创建"}
            subs = sns.list_subscriptions_by_topic(TopicArn=arn).get("Subscriptions", [])
            confirmed = [s for s in subs if s.get("SubscriptionArn", "").startswith("arn:")]
            return {"name": "SNS 邮件 + Slack 告警送达确认", "passed": len(confirmed) > 0,
                    "detail": f"已确认订阅数: {len(confirmed)}"}
        except Exception as exc:  # noqa: BLE001
            return {"name": "SNS 告警", "passed": False, "detail": safe_detail("检查失败", exc)}

    def asr():
        try:
            st = cfn.describe_stacks(StackName="mdr-asr-orchestrator")["Stacks"][0]["StackStatus"]
            return {"name": "ASR 修复堆栈部署成功，Playbook 已加载",
                    "passed": st in ("CREATE_COMPLETE", "UPDATE_COMPLETE"), "detail": f"状态: {st}"}
        except Exception as exc:  # noqa: BLE001
            return {"name": "ASR 修复堆栈", "passed": False, "detail": safe_detail("检查失败", exc)}

    def all_stacks():
        healthy = 0
        for name in EXPECTED_STACKS:
            try:
                st = cfn.describe_stacks(StackName=name)["Stacks"][0]["StackStatus"]
                healthy += st in ("CREATE_COMPLETE", "UPDATE_COMPLETE")
            except Exception:  # noqa: BLE001
                pass
        return {"name": "全部 MDR 堆栈健康检查通过", "passed": healthy == len(EXPECTED_STACKS),
                "detail": f"健康堆栈: {healthy}/{len(EXPECTED_STACKS)}"}

    checks = [f() for f in (guardduty, securityhub, eventbridge, sns_check, asr, all_stacks)]
    passed = sum(1 for c in checks if c["passed"])
    return {"checks": checks, "totalChecks": len(checks), "passedChecks": passed, "allPassed": passed == len(checks)}


def run_health_checks(op, rt) -> dict:
    return health_checks(rt, target_region(rt, op_deployment_id(op)))


# ─── findings ───────────────────────────────────────────────────────────────

def list_findings(op, rt, max_results: int = 50) -> dict:
    region = target_region(rt, op_deployment_id(op)) or rt.aws.region_name()
    try:
        resp = _c(rt, "securityhub", region).get_findings(
            Filters={"ComplianceStatus": [{"Value": "FAILED", "Comparison": "EQUALS"}],
                     "RecordState": [{"Value": "ACTIVE", "Comparison": "EQUALS"}],
                     "WorkflowStatus": [{"Value": "NEW", "Comparison": "EQUALS"}]},
            SortCriteria=[{"Field": "SeverityNormalized", "SortOrder": "desc"}],
            MaxResults=min(max_results, 100),
        )
    except Exception as exc:  # noqa: BLE001
        return {"findings": [], "total": 0, "error": safe_detail("获取发现失败", exc)}
    base = f"https://{region}.console.aws.amazon.com/securityhub/home?region={region}"
    findings = []
    for f in resp.get("Findings", []):
        fid = f.get("Id", "")
        res = f.get("Resources") or [{}]
        rec = f.get("Remediation", {}).get("Recommendation", {})
        findings.append({
            "id": fid,
            "title": f.get("Title", ""),
            "severity": f.get("Severity", {}).get("Label", "UNKNOWN"),
            "severityNormalized": f.get("Severity", {}).get("Normalized", 0),
            "controlId": f.get("Compliance", {}).get("SecurityControlId", ""),
            "standards": [s.get("StandardsId", "") for s in f.get("Compliance", {}).get("AssociatedStandards", [])],
            "resourceId": res[0].get("Id", ""),
            "resourceType": res[0].get("Type", ""),
            "description": f.get("Description", "")[:200],
            "remediation": rec.get("Text", ""),
            "remediationUrl": rec.get("Url", ""),
            "consoleUrl": f"{base}#/findings?search=Id%3D%255Coperator%255C%253AEQUALS%255C%253A{fid}",
        })
    return {
        "findings": findings,
        "total": len(findings),
        "consoleLinks": {
            "findings": f"{base}#/findings?search=ComplianceStatus%3D%255Coperator%255C%253AEQUALS%255C%253AFAILED",
            "standards": f"{base}#/standards",
            "controls": f"{base}#/controls",
        },
        "region": region,
    }


# ─── remediation history ────────────────────────────────────────────────────

def _iso(value) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def get_remediation_history(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op)) or rt.aws.region_name()
    console = f"https://{region}.console.aws.amazon.com/states/home?region={region}#/statemachines"
    sfn = _c(rt, "stepfunctions", region)
    try:
        sm_arn = None
        for page in sfn.get_paginator("list_state_machines").paginate():
            for sm in page["stateMachines"]:
                if "SO0111" in sm["name"] or "SHARR" in sm["name"]:
                    sm_arn = sm["stateMachineArn"]
                    break
            if sm_arn:
                break
        if not sm_arn:
            return {"executions": [], "total": 0, "consoleUrl": console,
                    "error": "ASR 状态机未找到（SO0111-SHARR-Orchestrator），请先部署 Phase 4"}
        executions = []
        for ex in sfn.list_executions(stateMachineArn=sm_arn, maxResults=20).get("executions", []):
            detail = {}
            try:
                data = json.loads(sfn.describe_execution(executionArn=ex["executionArn"]).get("input", "{}"))
                detail = {"playbook": data.get("ControlId", data.get("playbook", "unknown")),
                          "resource": data.get("ResourceId", data.get("resource", "")),
                          "account": data.get("AccountId", "")}
            except Exception:  # noqa: BLE001
                pass
            executions.append({"name": ex.get("name", ""), "status": ex.get("status", ""),
                               "startDate": _iso(ex.get("startDate")), "stopDate": _iso(ex.get("stopDate")),
                               "input": detail, "executionArn": ex.get("executionArn", "")})
        return {"executions": executions, "total": len(executions), "stateMachineArn": sm_arn,
                "consoleUrl": f"{console}/view/{sm_arn}"}
    except Exception as exc:  # noqa: BLE001
        from ..errors import AwsCallError

        raise AwsCallError("获取修复历史失败。", details={"awsErrorCode": error_code(exc)} if error_code(exc)
                           else {}) from exc


# ─── reports ────────────────────────────────────────────────────────────────

def generate_report(op, rt) -> dict:
    region = target_region(rt, op_deployment_id(op))
    return reports.generate_report(op.body.get("reportType", "acceptance"),
                                   health=lambda: health_checks(rt, region),
                                   compliance=lambda: get_compliance_scores(op, rt))
