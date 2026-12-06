"""Spike helper: list policies on the spike Policy Engine (name, status, first reason)."""
import json

import boto3

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
c = boto3.client("bedrock-agentcore-control", region_name="us-east-1")
tok = None
while True:
    r = c.list_policies(policyEngineId=out["PolicyEngineId"], **({"nextToken": tok} if tok else {}))
    for p in r.get("policies", []):
        print(p["name"], p["status"], (p.get("statusReasons") or [""])[0][:200].replace("\n", " "))
    tok = r.get("nextToken")
    if not tok:
        break
