// READ tools: all three roles may call. Every tool requires deploymentId, so a call
// without one is refused here as well as by the tool Lambda (defence in depth).
permit (
  principal is AgentCore::OAuthUser,
  action in AgentCore::Action::"mdr-read-tools",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  context.input has deploymentId &&
  principal.hasTag("mdr_role") &&
  ["MdrViewer", "MdrOperator", "MdrAdmin"].contains(principal.getTag("mdr_role"))
};
