"""Spike S4: create the rendered MDR Cedar policies one by one and record full validation results."""
import json
import sys
import time

import boto3

sys.path.insert(0, ".")
from infra.policy.render import render_set  # noqa: E402
from infra.spike.spike_stack import split_cedar  # noqa: E402

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
engine, gw_arn = out["PolicyEngineId"], out["GatewayArn"]
stage = sys.argv[1] if len(sys.argv) > 1 else "DESTRUCTIVE_OPERATIONS"
mode = sys.argv[2] if len(sys.argv) > 2 else None
c = boto3.client("bedrock-agentcore-control", region_name="us-east-1")

results = []
for f, text in zip(["read", "change", "destructive", "scope", "stage"], render_set(
        stage, gateway_arn=gw_arn, account_id="200226111370", allowed_regions=["us-east-1"])):
    for i, st in enumerate(split_cedar(text)):
        name = f"mdr_{f}_{i}_{stage.lower()[:6]}"
        kw = {"policyEngineId": engine, "name": name, "definition": {"cedar": {"statement": st}}}
        if mode:
            kw["validationMode"] = mode
        try:
            p = c.create_policy(**kw)
            pid = p["policyId"]
            for _ in range(30):
                g = c.get_policy(policyEngineId=engine, policyId=pid)
                if not g["status"].endswith("ING"):
                    break
                time.sleep(2)
            results.append({"file": f, "i": i, "status": g["status"], "reasons": g.get("statusReasons")})
        except Exception as e:  # noqa: BLE001
            results.append({"file": f, "i": i, "status": "CREATE_ERROR", "reasons": str(e)[:3000]})
print(json.dumps(results, indent=1, ensure_ascii=False))
