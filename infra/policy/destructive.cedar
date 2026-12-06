// DESTRUCTIVE tools: Admin only, with deployment ID and both approval IDs.
permit (
  principal is AgentCore::OAuthUser,
  action in AgentCore::Action::"mdr-destructive-tools",
  resource == AgentCore::Gateway::"{{GATEWAY_ARN}}"
)
when {
  principal.hasTag("mdr_role") &&
  principal.getTag("mdr_role") == "MdrAdmin" &&
  context.input has deploymentId &&
  context.input has approvalId &&
  context.input has confirmApprovalId
};
