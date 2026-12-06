"""End-to-end check of a deployed MDR-Deploy-Wizard stack with AgentCore (test account only).

No model call and no AWS change is executed by tools:
* Cognito users per role (random passwords kept in memory, SRP sign-in, users deleted at the end).
* Gateway (MCP) with each user's access token: tools/list visibility per role and stage (SHADOW),
  a READ tool call (proves interceptor → tool Lambda → PyJWT verification), a CHANGE call that
  must be denied, an out-of-scope deploymentId that must be denied.
* Runtime: no token → 401; valid token + empty prompt → 400 (identity verified, model not called).
* Approval API (ID token): create, read, role check, approve.

Usage: PYTHONPATH=build/srp python scripts/e2e/verify_deployment.py  (needs build/logs/prod-outputs.json)
Results: build/logs/e2e-results.json (no tokens or passwords are written).
"""

from __future__ import annotations

import json
import secrets
import string
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3

R, ACCOUNT = "us-east-1", "200226111370"
DEP = f"deploy-{ACCOUNT}-{R}"
out = json.load(open("build/logs/prod-outputs.json"))["MDR-Deploy-Wizard"]
POOL, CLIENT, API = out["UserPoolId"], out["UserPoolClientId"], out["ApiUrl"].rstrip("/")
idp = boto3.client("cognito-idp", region_name=R)
ac = boto3.client("bedrock-agentcore-control", region_name=R)
GATEWAY = next(g for g in ac.list_gateways()["items"] if g["name"] == "mdr-gateway")
GATEWAY_URL = ac.get_gateway(gatewayIdentifier=GATEWAY["gatewayId"])["gatewayUrl"]
RUNTIME = next(r for r in ac.list_agent_runtimes()["agentRuntimes"] if r["agentRuntimeName"] == "mdr_agent")
RUNTIME_URL = (f"https://bedrock-agentcore.{R}.amazonaws.com/runtimes/"
               + urllib.parse.quote(RUNTIME["agentRuntimeArn"], safe="") + "/invocations?qualifier=DEFAULT")
USERS = {"viewer": "MdrViewer", "operator": "MdrOperator", "admin": "MdrAdmin", "nogroup": None}


def user_name(short: str) -> str:
    return f"e2e-{short}@example.com"  # the pool signs in with e-mail


def password() -> str:
    return "Aa1!" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(28))


def sign_in(name: str, group: str | None) -> dict:
    from pycognito.aws_srp import AWSSRP

    try:
        idp.admin_create_user(UserPoolId=POOL, Username=name, MessageAction="SUPPRESS",
                              UserAttributes=[{"Name": "email", "Value": name},
                                              {"Name": "email_verified", "Value": "true"}])
    except idp.exceptions.UsernameExistsException:
        pass
    pw = password()
    idp.admin_set_user_password(UserPoolId=POOL, Username=name, Password=pw, Permanent=True)
    if group:
        idp.admin_add_user_to_group(UserPoolId=POOL, Username=name, GroupName=group)
    auth = AWSSRP(username=name, password=pw, pool_id=POOL, client_id=CLIENT, client=idp).authenticate_user()
    return auth["AuthenticationResult"]


def http(url, body=None, headers=None, method="POST"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})},
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def mcp(token, method, params, session):
    status, text = http(GATEWAY_URL, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                        {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                         "X-Mdr-Session-Id": session})
    if "data:" in text:
        text = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")][-1]
    try:
        return status, json.loads(text)
    except ValueError:
        return status, {"raw": text[:300]}


def tool_outcome(resp):
    status, body = resp
    if "error" in body:
        return "DENY:" + str(body["error"].get("message", ""))[:120]
    result = body.get("result", {})
    payload = result.get("structuredContent")
    if payload is None:
        try:
            payload = json.loads(result.get("content", [{}])[0].get("text", "{}"))
        except ValueError:
            payload = {}
    if isinstance(payload, dict) and payload.get("ok") is False:
        return "TOOL_ERROR:" + str(payload.get("error", {}).get("code"))
    return "ALLOW" if not result.get("isError") else "TOOL_ERROR"


results: dict = {"gatewayUrl": GATEWAY_URL, "runtime": RUNTIME["agentRuntimeName"]}
tokens = {}
try:
    for short, group in USERS.items():
        tokens[short] = sign_in(user_name(short), group)
    session = "e2e-session-" + uuid.uuid4().hex
    for short, auth in tokens.items():
        access = auth["AccessToken"]
        mcp(access, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                   "clientInfo": {"name": "e2e", "version": "1"}}, session)
        _, listed = mcp(access, "tools/list", {}, session)
        names = sorted(t["name"] for t in listed.get("result", {}).get("tools", []))
        row = {"visibleTools": len(names), "visibleRisks": sorted({n.split("___")[0] for n in names})}
        row["read_status"] = tool_outcome(mcp(access, "tools/call", {
            "name": "mdr-read-tools___get_deployment_status", "arguments": {"deploymentId": DEP}}, session))
        row["read_other_account"] = tool_outcome(mcp(access, "tools/call", {
            "name": "mdr-read-tools___get_deployment_status",
            "arguments": {"deploymentId": "deploy-111122223333-us-east-1"}}, session))
        row["change_without_approval"] = tool_outcome(mcp(access, "tools/call", {
            "name": "mdr-change-tools___send_test_notification",
            "arguments": {"deploymentId": DEP, "idempotencyKey": str(uuid.uuid4()), "approvalId": "e2e-missing-1"}},
            session))
        results[short] = row

    rt_session = "e2e-runtime-" + uuid.uuid4().hex
    results["runtime_no_token"] = http(RUNTIME_URL, {"prompt": "hi"},
                                       {"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": rt_session})[0]
    status, text = http(RUNTIME_URL, {"prompt": ""}, {"Authorization": f"Bearer {tokens['viewer']['AccessToken']}",
                                                      "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": rt_session})
    results["runtime_empty_prompt"] = {"status": status, "body": text[:300]}

    op_id = {"Authorization": tokens["operator"]["IdToken"]}
    vw_id = {"Authorization": tokens["viewer"]["IdToken"]}
    status, text = http(f"{API}/approvals", {"sessionId": rt_session, "toolName": "send_test_notification",
                                             "args": {"deploymentId": DEP}}, op_id)
    results["approval_create"] = status
    approval = json.loads(text).get("approval", {}) if status == 201 else {}
    if approval:
        aid = approval["approvalId"]
        results["approval_viewer_approve"] = http(f"{API}/approvals/{aid}/approve", {}, vw_id)[0]
        results["approval_get_by_viewer"] = http(f"{API}/approvals/{aid}", None, vw_id, "GET")[0]
        status, text = http(f"{API}/approvals/{aid}/approve", {}, op_id)
        results["approval_operator_approve"] = (status, json.loads(text).get("approval", {}).get("status"))
        results["approval_second_approve"] = http(f"{API}/approvals/{aid}/approve", {}, op_id)[0]
    else:
        results["approval_create_body"] = text[:300]
finally:
    for short in USERS:
        try:
            idp.admin_delete_user(UserPoolId=POOL, Username=user_name(short))
        except Exception:  # noqa: BLE001
            pass

json.dump(results, open("build/logs/e2e-results.json", "w"), indent=2, default=str)
print(json.dumps(results, indent=2, default=str))
