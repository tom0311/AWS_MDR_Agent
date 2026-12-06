// APPROVED_CHANGE and FULL_PHASE_DEPLOYMENT: close only the DESTRUCTIVE target.
forbid (principal, action in AgentCore::Action::"mdr-destructive-tools",
        resource == AgentCore::Gateway::"{{GATEWAY_ARN}}");
