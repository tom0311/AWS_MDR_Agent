"""Unit tests for the Compliance Lambda handler (task 9.5).

Rewritten: the handler no longer has module-level boto3 clients; AWS access goes
through the injected Runtime.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from lambdas.compliance import handler
from mdr_core import runtime as runtime_mod
from mdr_core.config import Settings
from mdr_core.errors import RepositoryUnavailableError
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.runtime import Runtime
from mdr_core.services import compliance


class Factory:
    def __init__(self, **clients):
        self.clients = clients

    def client(self, service, **kw):
        return self.clients.setdefault(service, MagicMock())

    def region_name(self, region=None):
        return region or "us-east-1"


@pytest.fixture
def rt(tmp_path: Path):
    compliance.clear_cache()
    sh = MagicMock()
    sh.get_findings.return_value = {"Findings": []}
    runtime = Runtime(settings=Settings.from_env({"LOCAL_MODE": "false", "MDR_STATE_FILE": str(tmp_path / "s.json"),
                                                  "ALLOWED_ORIGINS": "https://ui.example.com"}),
                      repo=LocalJsonRepository(tmp_path / "s.json"), aws=Factory(securityhub=sh))
    runtime_mod.set_runtime(runtime)
    yield runtime
    runtime_mod.set_runtime(None)
    compliance.clear_cache()


def proxy(method, path, body=None):
    return {"httpMethod": method, "path": path, "headers": {"Origin": "https://ui.example.com"},
            "body": json.dumps(body) if body is not None else None, "requestContext": {"requestId": "r-1"}}


class TestProxyEvents:
    @pytest.mark.parametrize("path,key", [("/compliance", "overallScore"), ("/health", "checks"),
                                          ("/findings", "findings"), ("/remediation-history", "executions")])
    def test_get_routes(self, rt, path, key):
        resp = handler.lambda_handler(proxy("GET", path), None)
        assert resp["statusCode"] == 200 and key in json.loads(resp["body"])
        assert resp["headers"]["Access-Control-Allow-Origin"] == "https://ui.example.com"

    def test_report_sop(self, rt):
        resp = handler.lambda_handler(proxy("POST", "/report", {"action": "generate_report", "reportType": "sop"}),
                                      None)
        body = json.loads(resp["body"])
        assert resp["statusCode"] == 200 and body["reportType"] == "sop" and len(body["sections"]) == 4

    def test_invalid_report_type(self, rt):
        resp = handler.lambda_handler(proxy("POST", "/report", {"reportType": "other"}), None)
        assert resp["statusCode"] == 400 and json.loads(resp["body"])["code"] == "VALIDATION_FAILED"

    def test_api_routes_not_served_by_compliance_paths(self, rt):
        assert handler.lambda_handler(proxy("GET", "/nope"), None)["statusCode"] == 404


class TestActionEvents:
    def test_sop_report_structure(self, rt):
        report = handler.lambda_handler({"action": "generate_report", "reportType": "sop"}, None)
        assert report["title"] == "MDR 运维手册 (SOP)"
        assert [s["heading"] for s in report["sections"]] == ["日常运维", "告警响应", "灰度→全自动切换", "工具维护"]

    def test_acceptance_report(self, rt):
        report = handler.lambda_handler({"action": "generate_report", "reportType": "acceptance"}, None)
        assert report["reportType"] == "acceptance" and report["summary"]["healthChecks"].endswith("通过")

    def test_health_and_compliance(self, rt):
        health = handler.lambda_handler({"action": "health_check"}, None)
        assert health["totalChecks"] == 6
        scores = handler.lambda_handler({"action": "get_compliance"}, None)
        assert scores["standards"] == {"FSBP": None, "CIS": None, "PCI_DSS": None}

    def test_compliance_when_hub_not_enabled(self, rt):
        rt.aws.clients["securityhub"].get_findings.side_effect = Exception("Security Hub not enabled")
        result = handler.lambda_handler({"action": "get_compliance"}, None)
        assert result["overallScore"] is None and result["standards"]["FSBP"] is None

    def test_findings_max_results(self, rt):
        handler.lambda_handler({"action": "get_findings", "maxResults": 500}, None)
        assert rt.aws.clients["securityhub"].get_findings.call_args.kwargs["MaxResults"] == 100

    def test_unknown_action(self, rt):
        with pytest.raises(ValueError):
            handler.lambda_handler({"action": "nope"}, None)


def test_compliance_works_without_table_permissions(tmp_path):
    """Phase 0 does not grant the Compliance Lambda table access (C10); region lookup must not break it."""
    repo = MagicMock()
    repo.get_latest_deployment.side_effect = RepositoryUnavailableError()
    compliance.clear_cache()
    runtime_mod.set_runtime(Runtime(settings=Settings.from_env({"LOCAL_MODE": "false"}), repo=repo,
                                    aws=Factory(securityhub=MagicMock(**{"get_findings.return_value": {"Findings": []}}))))
    try:
        resp = handler.lambda_handler(proxy("GET", "/compliance"), None)
    finally:
        runtime_mod.set_runtime(None)
        compliance.clear_cache()
    assert resp["statusCode"] == 200
