"""Spike S2/S3/S4: end-to-end auth + Policy matrix through the real Runtime and Gateway.

- Creates Cognito users spike-viewer/-operator/-admin/-nogroup (idempotent) with random
  passwords held only in memory, gets access tokens with USER_PASSWORD_AUTH.
- Calls the Runtime /invocations (Bearer token) for whoami, list and tool calls.
- Records allow/deny per case to build/logs/s2-s4-matrix.json. Tokens are never written.
"""
import json
import secrets
import string
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
POOL, CLIENT, RT = out["UserPoolId"], out["ClientId"], out["RuntimeArn"]
ACCOUNT = "200226111370"
idp = boto3.client("cognito-idp", region_name="us-east-1")
URL = ("https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/"
       + urllib.parse.quote(RT, safe="") + "/invocations?qualifier=DEFAULT")


def password():
    alphabet = string.ascii_letters + string.digits
    return "Aa1!" + "".join(secrets.choice(alphabet) for _ in range(28))


def token(user, group):
    try:
        idp.admin_create_user(UserPoolId=POOL, Username=user, MessageAction="SUPPRESS")
    except idp.exceptions.UsernameExistsException:
        pass
    pw = password()
    idp.admin_set_user_password(UserPoolId=POOL, Username=user, Password=pw, Permanent=True)
    if group:
        idp.admin_add_user_to_group(UserPoolId=POOL, Username=user, GroupName=group)
    r = idp.initiate_auth(ClientId=CLIENT, AuthFlow="USER_PASSWORD_AUTH",
                          AuthParameters={"USERNAME": user, "PASSWORD": pw})
    return r["AuthenticationResult"]["AccessToken"]


def invoke(tok, payload, session):
    headers = {"Content-Type": "application/json", "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(URL, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {"raw": e.read().decode(errors="replace")[:800]}


def verdict(status, body):
    if status != 200:
        return f"HTTP{status}"
    g = body.get("gateway", {})
    if "error" in g:
        return "DENY:" + str(g["error"].get("message", ""))[:160]
    res = g.get("result", {})
    if res.get("isError"):
        return "ERROR:" + json.dumps(res.get("content"))[:160]
    return "ALLOW"


DEP = f"deploy-{ACCOUNT}-us-east-1"
OTHER = "deploy-111122223333-us-east-1"
common = lambda: {"deploymentId": DEP, "idempotencyKey": str(uuid.uuid4()), "approvalId": "appr-12345678"}
CASES = {
    "read_ok": ("mdr-read-tools___check_prerequisites", {"deploymentId": DEP}),
    "read_other_account": ("mdr-read-tools___check_prerequisites", {"deploymentId": OTHER}),
    "change_ok": ("mdr-change-tools___deploy_phase", {**common(), "phase": "p1"}),
    "change_region_ok": ("mdr-change-tools___initialize_target_account",
                         {**common(), "accountId": ACCOUNT, "region": "us-east-1"}),
    "change_region_denied": ("mdr-change-tools___initialize_target_account",
                             {**common(), "accountId": ACCOUNT, "region": "eu-west-1"}),
    "destructive_ok": ("mdr-destructive-tools___reset_deployment_state",
                       {**common(), "confirmApprovalId": "appr-12345678"}),
}
USERS = {"viewer": "MdrViewer", "operator": "MdrOperator", "admin": "MdrAdmin", "nogroup": None}

results = {"no_token": verdict(*invoke(None, {"action": "whoami"}, "s" + uuid.uuid4().hex))}
for short, group in USERS.items():
    tok = token(f"spike-{short}", group)
    session = "spike-" + short + "-" + uuid.uuid4().hex  # >= 33 chars
    row = {"whoami": invoke(tok, {"action": "whoami"}, session)}
    st, body = invoke(tok, {"action": "list"}, session)
    tools = [t["name"] for t in body.get("gateway", {}).get("result", {}).get("tools", [])] if st == 200 else []
    row["list"] = {"status": st, "count": len(tools), "tools": tools,
                   "error": None if tools else json.dumps(body)[:400]}
    for case, (tool, args) in CASES.items():
        st, body = invoke(tok, {"tool": tool, "arguments": args}, session)
        row[case] = verdict(st, body)
        if case == "read_ok" and row[case] == "ALLOW":
            row["echo"] = body["gateway"]["result"].get("structuredContent") or body["gateway"]["result"].get("content")
    results[short] = row
    print(short, {k: (v if isinstance(v, str) else "...") for k, v in row.items()}, "list:", row["list"]["count"])

json.dump(results, open("build/logs/s2-s4-matrix.json", "w"), indent=2, default=str)
print(json.dumps(results, indent=2, default=str)[:6000])
