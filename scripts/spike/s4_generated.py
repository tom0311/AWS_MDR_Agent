"""Spike S4: validate the per-tool policies from infra/policy/generate.py on the real Policy Engine.

Usage: python scripts/spike/s4_generated.py [--cleanup-failed] [--stage STAGE]
- --cleanup-failed: first delete CREATE_FAILED policies (left by s4_policies.py).
Creates one policy per generated statement (name gen_<n>), waits for a final status, and keeps
ACTIVE ones (needed for the S4 allow/deny matrix). Results: build/logs/s4-generated.json.
"""
import argparse
import json
import re
import time

import boto3

from infra.policy.generate import policy_set

ap = argparse.ArgumentParser()
ap.add_argument("--cleanup-failed", action="store_true")
ap.add_argument("--stage", default="DESTRUCTIVE_OPERATIONS")
args = ap.parse_args()

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
E, GW = out["PolicyEngineId"], out["GatewayArn"]
c = boto3.client("bedrock-agentcore-control", region_name="us-east-1")


def all_policies():
    items, tok = [], None
    while True:
        r = c.list_policies(policyEngineId=E, **({"nextToken": tok} if tok else {}))
        items += r.get("policies", [])
        tok = r.get("nextToken")
        if not tok:
            return items


if args.cleanup_failed:
    for p in all_policies():
        if p["status"] == "CREATE_FAILED":
            c.delete_policy(policyEngineId=E, policyId=p["policyId"])
            print("deleted failed", p["name"])

existing = {p["name"] for p in all_policies()}
results = {}
for st in policy_set(args.stage, gateway_arn=GW, account_id="200226111370", allowed_regions=["us-east-1"]):
    label = st.splitlines()[0].lstrip("/ ").strip()
    m = re.search(r"tool (\w+)$", label) or re.search(r"(mdr-\w+-tools) closed", label)
    name = "gen_" + m.group(1).replace("-", "_")
    if name in existing:
        results[name] = ("SKIPPED_EXISTS", "")
        continue
    try:
        pid = c.create_policy(policyEngineId=E, name=name, definition={"cedar": {"statement": st}})["policyId"]
        for _ in range(45):
            g = c.get_policy(policyEngineId=E, policyId=pid)
            if not g["status"].endswith("ING"):
                break
            time.sleep(2)
        results[name] = (g["status"], " ".join(g.get("statusReasons") or [])[:1500])
    except Exception as e:  # noqa: BLE001 - spike: record and continue
        results[name] = ("ERROR", str(e)[:1500])
    print(name, results[name][0], "|", results[name][1].replace("\n", " ")[:300])

json.dump(results, open("build/logs/s4-generated.json", "w"), indent=2)
print("ACTIVE", sum(v[0] == "ACTIVE" for v in results.values()), "/", len(results))
