"""Valid request samples per API_CONTRACT route, plus Hypothesis strategies over them."""

from __future__ import annotations

import json

from hypothesis import strategies as st

from mdr_core.contract.api_contract import API_CONTRACT, Route

DEP = "deploy-123456789012-us-east-1"

# (method, concrete path, body or None, query)
VALID_REQUESTS: dict[str, list[tuple[str, str, dict | None, dict]]] = {
    "initialize_auth": [("POST", "/auth", {"accountId": "123456789012", "region": "us-east-1"}, {})],
    "verify_connection": [("POST", "/verify", {"roleArn": "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role",
                                                "externalId": "norvex-mdr-1a2b3c4d-9012", "deploymentId": DEP}, {})],
    "deploy_optional_item": [("POST", "/deploy/optional", {"item": i}, {})
                             for i in ("s3_public_block", "ebs_encryption", "password_policy", "access_analyzer")],
    "deploy_phase": [
        ("POST", "/deploy/p1", {"deploymentId": DEP}, {}),
        ("POST", "/deploy/p2", {"deploymentId": DEP, "params": {"guardduty_frequency": "15", "fsbp": "true",
                                                                "cis": "true", "pci": "false"}}, {}),
        ("POST", "/deploy/p3", {"deploymentId": DEP, "params": {"email": "secops@example.com"}}, {}),
        ("POST", "/deploy/p4", {"deploymentId": DEP, "params": {}}, {}),
    ],
    "get_status_all": [("GET", "/status/all", None, {}), ("GET", "/status/all", None, {"deploymentId": DEP})],
    "get_status": [("GET", f"/status/{p}", None, {}) for p in ("p1", "p2", "p3", "p4", "p5")],
    "check_p1": [("GET", "/check/p1", None, {})],
    "check_p2": [("GET", "/check/p2", None, {})],
    "check_p3": [("GET", "/check/p3", None, {})],
    "get_compliance_scores": [("GET", "/compliance", None, {})],
    "run_health_checks": [("GET", "/health", None, {})],
    "list_findings": [("GET", "/findings", None, {})],
    "get_remediation_history": [("GET", "/remediation-history", None, {})],
    "generate_report": [("POST", "/report", {"action": "generate_report", "reportType": t}, {})
                        for t in ("acceptance", "sop", "baseline")],
    "subscribe_email": [("POST", "/sns/subscribe", {"email": "secops@example.com",
                                                    "topicName": "mdr-security-alerts"}, {})],
    "send_test_notification": [("POST", "/sns/test", {}, {})],
    "cleanup_preflight": [("GET", "/cleanup/preflight", None, {})],
    "start_cleanup": [("POST", "/cleanup", {"resetState": False, "emptyBuckets": True}, {})],
    "cleanup_status": [("GET", "/cleanup/status", None, {})],
    "retry_cleanup": [("POST", "/cleanup/retry", {}, {})],
    "create_approval": [("POST", "/approvals", {"sessionId": "mdr-session-" + "a" * 36, "toolName": "deploy_phase",
                                                "args": {"deploymentId": DEP, "phase": "p1"}}, {})],
    "get_approval": [("GET", "/approvals/abcdefgh-1234", None, {})],
    "approve_approval": [("POST", "/approvals/abcdefgh-1234/approve", {}, {}),
                         ("POST", "/approvals/abcdefgh-1234/approve", {"confirmationPhrase": f"DELETE {DEP}"}, {})],
    "reject_approval": [("POST", "/approvals/abcdefgh-1234/reject", {}, {})],
}

assert set(VALID_REQUESTS) == {r.operation for r in API_CONTRACT}

ROUTES_BY_OP: dict[str, Route] = {r.operation: r for r in API_CONTRACT}

INJECTIONS = [
    "arn:aws:iam::999999999999:role/Admin",
    "https://evil.example.com/x.yaml",
    "cloudformation:DeleteStack",
    "$(rm -rf /)",
    "'; DROP TABLE x; --",
    "cn-north-1",
]

valid_requests = st.sampled_from([req for reqs in VALID_REQUESTS.values() for req in reqs])


def _string_fields(schema: dict, prefix=()) -> list[tuple[tuple[str, ...], dict]]:
    out = []
    for name, sub in (schema.get("properties") or {}).items():
        path = prefix + (name,)
        if sub.get("type") == "string" and ("pattern" in sub or "enum" in sub or "format" in sub):
            out.append((path, sub))
        if sub.get("type") == "object":
            out.extend(_string_fields(sub, path))
    return out


def _set(body: dict, path: tuple[str, ...], value) -> dict:
    body = json.loads(json.dumps(body))
    cur = body
    for key in path[:-1]:
        cur = cur.setdefault(key, {})
    cur[path[-1]] = value
    return body


@st.composite
def invalid_requests(draw):
    """(method, path, raw_body_or_None, query) that must fail validation."""
    method, path, body, query = draw(valid_requests)
    route = next(r for r in API_CONTRACT if r.match(method, path) is not None)
    injected = draw(st.sampled_from(INJECTIONS))

    if method == "GET":
        kind = draw(st.sampled_from(["extra_query", "bad_deployment"] if route.query_schema and "deploymentId" in
                                    (route.query_schema.get("properties") or {}) else ["extra_query"]))
        if kind == "extra_query":
            return method, path, None, {**query, draw(st.sampled_from(["action", "roleArn", "url", "x"])): injected}
        return method, path, None, {"deploymentId": injected}

    schema = route.request_schema
    options = ["extra_field", "not_object", "wrong_type"]
    if schema.get("required"):
        options.append("drop_required")
    if _string_fields(schema):
        options.append("inject_string")
    kind = draw(st.sampled_from(options))

    if kind == "extra_field":
        field = draw(st.sampled_from(["boto3Action", "service", "arn", "templateUrl", "script", "accountId2"]))
        return method, path, json.dumps({**body, field: injected}), query
    if kind == "not_object":
        return method, path, json.dumps(draw(st.sampled_from([[1, 2], "text", 42, None, True]))), query
    if kind == "drop_required":
        name = draw(st.sampled_from(schema["required"]))
        return method, path, json.dumps({k: v for k, v in body.items() if k != name}), query
    if kind == "wrong_type":
        props = schema.get("properties") or {}
        if not props:
            return method, path, json.dumps({"unexpected": injected}), query
        name = draw(st.sampled_from(sorted(props)))
        expected = props[name].get("type")
        wrong = {"string": 123, "boolean": "true", "object": "x", "integer": "1"}.get(expected, [injected])
        return method, path, json.dumps({**body, name: wrong}), query
    field_path, sub = draw(st.sampled_from(_string_fields(schema)))
    if injected == "cn-north-1" and field_path[-1] not in {"region", "deploymentId"}:
        injected = INJECTIONS[0]  # a China region is only invalid where a region is expected
    if field_path[-1] == "deploymentId" and injected == "cn-north-1":
        injected = "deploy-123456789012-cn-north-1"
    return method, path, json.dumps(_set(body, field_path, injected)), query
