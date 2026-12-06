"""Delivery reports (from ``lambdas/compliance/handler.py::generate_report``).

``generate_report`` is pure: health and compliance data come from the injected
callables, so the same code serves LOCAL_MODE (simulated data) and AWS mode.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from ..errors import ValidationError

REPORT_TYPES = ("acceptance", "sop", "baseline")


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def generate_report(report_type: str, *, health: Callable[[], dict], compliance: Callable[[], dict]) -> dict:
    timestamp = _timestamp()
    if report_type == "acceptance":
        return _acceptance(timestamp, health(), compliance())
    if report_type == "sop":
        return _sop(timestamp)
    if report_type == "baseline":
        return _baseline(timestamp, compliance())
    raise ValidationError("不支持的报告类型。", details={"field": "body.reportType"})


def _acceptance(timestamp: str, health: dict, compliance: dict) -> dict:
    return {
        "title": "MDR 部署验收报告",
        "generatedAt": timestamp,
        "summary": {
            "healthChecks": f"{health['passedChecks']}/{health['totalChecks']} 通过",
            "overallScore": compliance.get("overallScore"),
            "standards": compliance.get("standards", {}),
        },
        "checks": health["checks"],
        "recommendation": "所有检查通过，MDR 安全体系已在目标账户内全部就绪。"
        if health["allPassed"]
        else "部分检查未通过，建议排查后重新验证。",
        "reportType": "acceptance",
    }


def _sop(timestamp: str) -> dict:
    return {
        "title": "MDR 运维手册 (SOP)",
        "generatedAt": timestamp,
        "sections": [
            {"heading": "日常运维", "items": [
                "每周登录 Security Hub 查看合规评分变化",
                "关注邮件/Slack 安全告警，中危以上需 24h 内研判",
                "每月审查 ASR 修复执行记录（Step Functions 历史）",
            ]},
            {"heading": "告警响应", "items": [
                "HIGH/CRITICAL: 立即响应，确认是否为误报",
                "MEDIUM: 24h 内研判，决定是否需要修复",
                "低危/信息: 周度汇总审查",
            ]},
            {"heading": "灰度→全自动切换", "items": [
                "观察 ASR 修复行为 2-4 周，确认无误报",
                "在 Phase 4 页面将修复模式切换为全自动",
                "或在 Security Hub 控制台通过 Actions 菜单手动触发修复",
            ]},
            {"heading": "工具维护", "items": [
                "工具常驻成本 < $1/月，无需特殊维护",
                "版本更新: 更新 MDR-Deploy-Wizard 堆栈即可",
                "卸载: 删除 MDR-Deploy-Wizard 堆栈（安全资源可保留）",
            ]},
        ],
        "reportType": "sop",
    }


def _baseline(timestamp: str, compliance: dict) -> dict:
    return {
        "title": "MDR 合规基线报告",
        "generatedAt": timestamp,
        "baseline": {
            "overallScore": compliance.get("overallScore"),
            "standards": compliance.get("standards", {}),
            "severityDistribution": compliance.get("severityDistribution", {}),
        },
        "deployment": {
            "detectionSources": ["GuardDuty", "Security Hub", "Config", "CloudTrail"],
            "findingFrequency": "15 分钟",
            "remediationPlaybooks": ["S3 公开访问阻断", "安全组高危端口收敛", "CloudTrail 日志加密"],
            "notificationChannels": ["Email (SNS)", "Slack (Chatbot)"],
        },
        "reportType": "baseline",
    }
