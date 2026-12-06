"""Spike S4 stage check: add or remove the SHADOW stage forbid policies (gen_stage_*).

Usage: python scripts/spike/s4_stage.py add|remove
"""
import json
import re
import sys
import time

import boto3

from infra.policy.generate import stage_policies

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
E, GW = out["PolicyEngineId"], out["GatewayArn"]
c = boto3.client("bedrock-agentcore-control", region_name="us-east-1")

if sys.argv[1] == "add":
    for st in stage_policies("SHADOW", gateway_arn=GW):
        name = "gen_stage_" + re.search(r"mdr-(\w+)-tools closed", st).group(1)
        pid = c.create_policy(policyEngineId=E, name=name, definition={"cedar": {"statement": st}})["policyId"]
        for _ in range(45):
            g = c.get_policy(policyEngineId=E, policyId=pid)
            if not g["status"].endswith("ING"):
                break
            time.sleep(2)
        print(name, g["status"], " ".join(g.get("statusReasons") or [])[:300])
else:
    tok, stage = None, []
    while True:  # list_policies is paginated
        r = c.list_policies(policyEngineId=E, **({"nextToken": tok} if tok else {}))
        stage += [p for p in r.get("policies", []) if p["name"].startswith("gen_stage_")]
        tok = r.get("nextToken")
        if not tok:
            break
    for p in stage:
        c.delete_policy(policyEngineId=E, policyId=p["policyId"])
        print("deleted", p["name"])
