// CHANGE tools: Operator / Admin, with an approval ID and a deployment ID.
permit (
  principal is AgentCore::OAuthUser,
  action in AgentCore::Action::"mdr-change-tools",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("mdr_role") &&
  ["MdrOperator", "MdrAdmin"].contains(principal.getTag("mdr_role")) &&
  context.input has deploymentId &&
  context.input has approvalId
};
