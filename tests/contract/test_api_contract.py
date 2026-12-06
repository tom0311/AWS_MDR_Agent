"""API_CONTRACT matches the frontend (task 4.2; Requirement 5.1)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from mdr_core.contract.api_contract import API_CONTRACT, find_route
from mdr_core.contract.validation import first_error

ROOT = Path(__file__).resolve().parents[2]
API_TS = ROOT / "frontend" / "src" / "services" / "api.ts"


def frontend_routes() -> set[tuple[str, str]]:
    """Parse ``api.ts``: each ``request<...>(path, {method: ...})`` call."""
    text = API_TS.read_text(encoding="utf-8")
    routes = set()
    for m in re.finditer(r"request<[^(]*?>\(\s*([`'])(.+?)\1(.*?)\)\s*,?\s*\n\s*(?:\w+:|};)", text, re.S):
        raw_path, rest = m.group(2), m.group(3)
        path = re.sub(r"\$\{(\w+)\}", r"{\1}", raw_path)
        method_m = re.search(r"method:\s*'(\w+)'", rest)
        routes.add(((method_m.group(1) if method_m else "GET").upper(), path))
    return routes


def test_parser_finds_all_frontend_calls() -> None:
    calls = len(re.findall(r"request<", API_TS.read_text(encoding="utf-8"))) - 1  # minus the definition
    assert len(frontend_routes()) == calls


AGENT_API_TS = ROOT / "frontend" / "src" / "agent" / "agentApi.ts"


def agent_api_routes() -> set[tuple[str, str]]:
    """Parse ``agent/agentApi.ts`` (Agent mode, task 20.8): approval and status calls.

    Each ``request<...>(path ...)`` up to its ``.then``/end of statement; ``${...}`` in a path
    segment is the ``{approvalId}`` parameter; the query string is dropped.
    """
    text = AGENT_API_TS.read_text(encoding="utf-8")
    routes = set()
    for m in re.finditer(r"request<[^(]*?>\(\s*([`'])(.+?)\1(.*?)(?:\.then|;\n)", text, re.S):
        raw_path, rest = m.group(2), m.group(3)
        path = re.sub(r"\$\{[^}]*\}", "{approvalId}", raw_path.split("?")[0])
        method_m = re.search(r"method:\s*'(\w+)'", rest)
        routes.add(((method_m.group(1) if method_m else "GET").upper(), path))
    return routes


def test_agent_api_parser_finds_all_calls() -> None:
    assert len(agent_api_routes()) == len(re.findall(r"request<", AGENT_API_TS.read_text(encoding="utf-8")))


def test_contract_equals_frontend_routes() -> None:
    contract = {(r.method, r.path) for r in API_CONTRACT}
    assert contract == frontend_routes() | agent_api_routes()


# Real request bodies, taken from frontend/src/pages/*.tsx and services/*.ts.
DEP = "deploy-123456789012-us-east-1"
FRONTEND_REQUESTS = [
    ("POST", "/auth", {"accountId": "123456789012", "region": "us-east-1"}),
    ("POST", "/verify", {"roleArn": "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role",
                         "externalId": "norvex-mdr-1a2b3c4d-9012", "deploymentId": DEP}),
    ("POST", "/deploy/p1", {"deploymentId": DEP}),
    ("POST", "/deploy/p2", {"deploymentId": DEP, "params": {"guardduty_frequency": "15", "fsbp": "true",
                                                            "cis": "true", "pci": "false"}}),
    ("POST", "/deploy/p2", {"deploymentId": DEP, "params": {"guardduty_frequency": "360", "fsbp": "false",
                                                            "cis": "false", "pci": "true"}}),
    ("POST", "/deploy/p3", {"deploymentId": DEP, "params": {"email": "secops@example.com"}}),
    ("POST", "/deploy/p3", {"deploymentId": DEP, "params": {"email": ""}}),
    ("POST", "/deploy/p4", {"deploymentId": DEP, "params": {}}),
    ("POST", "/deploy/optional", {"item": "s3_public_block"}),
    ("POST", "/deploy/optional", {"item": "ebs_encryption"}),
    ("POST", "/deploy/optional", {"item": "password_policy"}),
    ("POST", "/deploy/optional", {"item": "access_analyzer"}),
    ("POST", "/report", {"action": "generate_report", "reportType": "acceptance"}),
    ("POST", "/report", {"action": "generate_report", "reportType": "sop"}),
    ("POST", "/report", {"action": "generate_report", "reportType": "baseline"}),
    ("POST", "/sns/subscribe", {"email": "secops@example.com", "topicName": "mdr-security-alerts"}),
    ("POST", "/sns/test", {}),
    ("POST", "/cleanup", {"resetState": False, "emptyBuckets": True}),
    ("POST", "/cleanup/retry", {}),
]


@pytest.mark.parametrize("method,path,body", FRONTEND_REQUESTS)
def test_frontend_request_bodies_validate(method, path, body) -> None:
    found = find_route(method, path)
    assert found is not None, (method, path)
    route, params = found
    assert first_error(body, route.request_schema) is None
    for name, value in params.items():
        assert first_error(value, route.path_params[name]) is None


@pytest.mark.parametrize("method,path,expected", [
    ("POST", "/deploy/optional", "deploy_optional_item"),
    ("POST", "/deploy/p3", "deploy_phase"),
    ("GET", "/status/all", "get_status_all"),
    ("GET", "/status/p5", "get_status"),
    ("GET", "/cleanup/status", "cleanup_status"),
])
def test_static_paths_win(method, path, expected) -> None:
    assert find_route(method, path)[0].operation == expected


@pytest.mark.parametrize("method,path", [("GET", "/auth"), ("DELETE", "/cleanup"), ("GET", "/nope"),
                                         ("POST", "/deploy/p1/extra")])
def test_unknown_routes(method, path) -> None:
    assert find_route(method, path) is None


@pytest.mark.parametrize("path,body", [
    ("/deploy/p2", {"deploymentId": DEP, "params": {"boto3_action": "DeleteStack"}}),
    ("/verify", {"roleArn": "arn:aws:iam::123456789012:role/AdminRole", "externalId": "x1"}),
    ("/auth", {"accountId": "12345", "region": "us-east-1"}),
    ("/deploy/optional", {"item": "disable_guardduty"}),
    ("/auth", {"accountId": "123456789012", "region": "cn-north-1"}),
    ("/verify", {"roleArn": "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role",
                 "externalId": "arn:aws:iam::999999999999:role/Admin"}),
    ("/deploy/p1", {"deploymentId": "deploy-123456789012-cn-northwest-1"}),
])
def test_dangerous_inputs_rejected(path, body) -> None:
    route, _ = find_route("POST", path)
    assert first_error(body, route.request_schema) is not None


def test_risk_and_auth_labels() -> None:
    by_op = {r.operation: r for r in API_CONTRACT}
    assert by_op["initialize_auth"].auth == "none"
    assert all(r.auth == "cognito" for r in API_CONTRACT if r.operation != "initialize_auth")
    assert {r.operation for r in API_CONTRACT if r.risk == "DESTRUCTIVE"} == {"start_cleanup", "retry_cleanup"}
    assert {r.operation for r in API_CONTRACT if r.target == "compliance"} == {
        "get_compliance_scores", "run_health_checks", "list_findings", "get_remediation_history", "generate_report"}
