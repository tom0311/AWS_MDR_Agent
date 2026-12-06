"""Spike S4 probe: which Cedar forms pass AgentCore Policy validation. Deletes what it creates."""
import json, sys, time
import boto3
out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
E, GW = out["PolicyEngineId"], out["GatewayArn"]
c = boto3.client("bedrock-agentcore-control", region_name="us-east-1")
T = 'AgentCore::Action::"mdr-read-tools___check_prerequisites"'
TC = 'AgentCore::Action::"mdr-change-tools___deploy_phase"'
R = f'AgentCore::Gateway::"{GW}"'
probes = {
 "tag_eq_or": f'permit(principal is AgentCore::OAuthUser, action == {T}, resource == {R}) when {{ principal.hasTag("mdr_role") && (principal.getTag("mdr_role") == "MdrViewer" || principal.getTag("mdr_role") == "MdrAdmin") }};',
 "tag_contains": f'permit(principal is AgentCore::OAuthUser, action == {T}, resource == {R}) when {{ principal.hasTag("mdr_role") && ["MdrViewer"].contains(principal.getTag("mdr_role")) }};',
 "tag_like": f'permit(principal is AgentCore::OAuthUser, action == {T}, resource == {R}) when {{ principal.hasTag("mdr_role") && principal.getTag("mdr_role") like "Mdr*" }};',
 "tool_input_has": f'permit(principal is AgentCore::OAuthUser, action == {TC}, resource == {R}) when {{ context.input has approvalId && context.input.deploymentId like "deploy-200226111370-*" }};',
 "tool_input_region_undeclared": f'forbid(principal, action == {T}, resource == {R}) when {{ context.input has region && context.input.region != "us-east-1" }};',
 "group_no_input": f'permit(principal is AgentCore::OAuthUser, action in AgentCore::Action::"mdr-read-tools", resource == {R}) when {{ principal.hasTag("mdr_role") && principal.getTag("mdr_role") == "MdrViewer" }};',
 "forbid_all_change_group": f'forbid(principal, action in AgentCore::Action::"mdr-change-tools", resource == {R});',
 "action_list_input": f'permit(principal is AgentCore::OAuthUser, action in [{TC}, AgentCore::Action::"mdr-change-tools___retry_failed_deployment"], resource == {R}) when {{ context.input has approvalId }};',
}
res = {}
for k, st in probes.items():
    try:
        pid = c.create_policy(policyEngineId=E, name=f"probe_{k}", definition={"cedar": {"statement": st}})["policyId"]
        for _ in range(30):
            g = c.get_policy(policyEngineId=E, policyId=pid)
            if not g["status"].endswith("ING"): break
            time.sleep(2)
        res[k] = (g["status"], (g.get("statusReasons") or [""])[0][:600])
        if g["status"] != "CREATE_FAILED":
            c.delete_policy(policyEngineId=E, policyId=pid)
    except Exception as e:
        res[k] = ("ERROR", str(e)[:600])
for k, v in res.items(): print(k, v[0], "|", v[1].replace("\n", " ")[:500])
