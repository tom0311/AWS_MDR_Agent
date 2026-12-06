"""Cognito Pre Token Generation (V2) trigger: inject ``mdr_role`` into both tokens.

The role is derived only from ``request.groupConfiguration.groupsToOverride``
(the user's Cognito groups). User attributes are never consulted.
"""

from __future__ import annotations

# Highest privilege first.
MDR_GROUPS = ("MdrAdmin", "MdrOperator", "MdrViewer")


def highest_mdr_role(groups) -> str | None:
    if not isinstance(groups, (list, tuple)):
        return None
    present = {g for g in groups if isinstance(g, str)}
    for role in MDR_GROUPS:
        if role in present:
            return role
    return None


def _section(parent: dict, key: str) -> dict:
    value = parent.get(key)
    if not isinstance(value, dict):
        value = parent[key] = {}
    return value


def handler(event, context=None):
    request = event.get("request") if isinstance(event, dict) else None
    group_cfg = (request or {}).get("groupConfiguration") or {}
    role = highest_mdr_role(group_cfg.get("groupsToOverride"))
    if role is None:
        return event
    # Cognito sends present-but-null fields (e.g. "claimsAndScopeOverrideDetails": null),
    # so replace None as well as missing keys.
    response = _section(event, "response")
    details = _section(response, "claimsAndScopeOverrideDetails")
    for key in ("idTokenGeneration", "accessTokenGeneration"):
        claims = _section(_section(details, key), "claimsToAddOrOverride")
        claims["mdr_role"] = role
    return event


lambda_handler = handler  # entry point named in the CDK stacks (bootstrap and spike)
