// SHADOW: close CHANGE and DESTRUCTIVE targets.
forbid (principal, action in AgentCore::Action::"mdr-change-tools",
        resource == AgentCore::Gateway::"{{GATEWAY_ARN}}");
forbid (principal, action in AgentCore::Action::"mdr-destructive-tools",
        resource == AgentCore::Gateway::"{{GATEWAY_ARN}}");
