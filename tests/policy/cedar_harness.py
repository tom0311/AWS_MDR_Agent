"""Build cedarpy requests in the AgentCore Policy entity model (design section 11)."""

from __future__ import annotations

import cedarpy

from infra.policy.render import render_set

ACCOUNT = "123456789012"
OTHER_ACCOUNT = "999999999999"
REGIONS = ["us-east-1", "us-west-2"]
GATEWAY_ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:gateway/mdr-gateway-abc123"
TARGETS = ("mdr-read-tools", "mdr-change-tools", "mdr-destructive-tools")
GATEWAY_TYPE = "AgentCore::Gateway"


def policies_for(stage: str | None, *, gateway_arn: str = GATEWAY_ARN, account_id: str = ACCOUNT,
                 allowed_regions=REGIONS) -> str:
    """Policy text for a stage; ``None`` means base policies only (same as DESTRUCTIVE_OPERATIONS)."""
    return "\n".join(render_set(stage or "DESTRUCTIVE_OPERATIONS", gateway_arn=gateway_arn,
                                account_id=account_id, allowed_regions=allowed_regions))


def entities(*, tags: dict | None, target: str | None, action_name: str, gateway_arn: str = GATEWAY_ARN) -> list[dict]:
    ents: list[dict] = [
        {"uid": {"type": "AgentCore::OAuthUser", "id": "user-1"}, "attrs": {}, "parents": [], "tags": tags or {}},
        {"uid": {"type": GATEWAY_TYPE, "id": gateway_arn}, "attrs": {}, "parents": []},
    ]
    for t in TARGETS:
        ents.append({"uid": {"type": "AgentCore::Action", "id": t}, "attrs": {}, "parents": []})
    parents = [{"type": "AgentCore::Action", "id": target}] if target else []
    ents.append({"uid": {"type": "AgentCore::Action", "id": action_name}, "attrs": {}, "parents": parents})
    return ents


def is_allowed(policies: str, *, role: str | None, target: str | None, tool: str, args: dict,
               extra_tags: dict | None = None, gateway_arn: str = GATEWAY_ARN) -> bool:
    """Evaluate one tool call. ``target=None`` models an unregistered action (no parent group)."""
    tags = dict(extra_tags or {})
    if role is not None:
        tags["mdr_role"] = role
    action_name = f"{target or 'unregistered-target'}___{tool}"
    request = {
        "principal": 'AgentCore::OAuthUser::"user-1"',
        "action": f'AgentCore::Action::"{action_name}"',
        "resource": f'{GATEWAY_TYPE}::"{gateway_arn}"',
        "context": {"input": args},
    }
    result = cedarpy.is_authorized(request, policies, entities(tags=tags, target=target, action_name=action_name,
                                                               gateway_arn=gateway_arn))
    return result.decision == cedarpy.Decision.Allow
