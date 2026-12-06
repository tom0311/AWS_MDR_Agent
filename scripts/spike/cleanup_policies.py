"""Spike cleanup: delete the script-created policies (gen_*, probe_*) so the stack can delete the engine."""
import json
import time

import boto3

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
E = out["PolicyEngineId"]
c = boto3.client("bedrock-agentcore-control", region_name="us-east-1")


def listed():
    items, tok = [], None
    while True:
        r = c.list_policies(policyEngineId=E, **({"nextToken": tok} if tok else {}))
        items += r.get("policies", [])
        tok = r.get("nextToken")
        if not tok:
            return items


for p in listed():
    if p["name"].startswith(("gen_", "probe_", "mdr_")):
        c.delete_policy(policyEngineId=E, policyId=p["policyId"])
for _ in range(30):
    left = listed()
    if not left:
        break
    time.sleep(3)
print("remaining:", [(p["name"], p["status"]) for p in listed()])
