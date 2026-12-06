// Parameter scope for every tool. forbid overrides permit.
// Single-account MVP: deploymentId is deploy-<accountId>-<region>.
forbid (principal, action, resource is AgentCore::Gateway)
when {
  context.input has deploymentId &&
  !(context.input.deploymentId like "deploy-{{ACCOUNT_ID}}-*")
};

forbid (principal, action, resource is AgentCore::Gateway)
when {
  context.input has region &&
  !({{ALLOWED_REGIONS}}.contains(context.input.region))
};
