"""Generate per-tool AgentCore Policy Cedar statements from the tool catalog (spike S4 result).

The real AgentCore Policy validator (Cedar schema built from the Gateway's tool schemas)
rejected the template policies in this directory:
- ``context.input`` is not available on an action group (``action in <Target>``); it is only
  typed for a specific tool action;
- a tool may only reference input fields its own schema declares (a ``region`` check on a
  tool without ``region`` is rejected as "Overly Restrictive").

So every tool gets exactly one ``permit`` scoped to that tool action, with:
- the role condition for its risk (READ: Viewer/Operator/Admin; CHANGE: Operator/Admin;
  DESTRUCTIVE: Admin), written with ``==`` / ``||`` on the ``mdr_role`` tag;
- ``context.input.deploymentId like "deploy-<account>-*"`` (every tool requires deploymentId),
  which replaces the former ``scope.cedar`` forbid;
- ``context.input has approvalId`` / ``confirmApprovalId`` for CHANGE / DESTRUCTIVE;
- an allowed-region condition only on tools whose schema declares ``region``.

Release stages stay group-level ``forbid`` statements without input (validated as accepted).
Anything not permitted is denied by default.
"""

from __future__ import annotations

from collections.abc import Iterable

from tools.catalog import CATALOG, TARGETS

from .render import _check_account, _check_arn, _check_regions

ROLES_BY_RISK = {
    "READ": ("MdrViewer", "MdrOperator", "MdrAdmin"),
    "CHANGE": ("MdrOperator", "MdrAdmin"),
    "DESTRUCTIVE": ("MdrAdmin",),
}
STAGE_CLOSED_TARGETS = {
    "SHADOW": ("mdr-change-tools", "mdr-destructive-tools"),
    "APPROVED_CHANGE": ("mdr-destructive-tools",),
    "FULL_PHASE_DEPLOYMENT": ("mdr-destructive-tools",),
    "DESTRUCTIVE_OPERATIONS": (),
}


def _role_condition(risk: str) -> str:
    alternatives = " || ".join(f'principal.getTag("mdr_role") == "{r}"' for r in ROLES_BY_RISK[risk])
    return f'principal.hasTag("mdr_role") && ({alternatives})'


def tool_policy(name: str, *, gateway_arn: str, account_id: str, allowed_regions: Iterable[str]) -> str:
    spec = CATALOG[name]
    arn, account, regions = _check_arn(gateway_arn), _check_account(account_id), _check_regions(allowed_regions)
    props = spec.input_schema.get("properties", {})
    required = set(spec.input_schema.get("required", []))
    conditions = [_role_condition(spec.risk), f'context.input.deploymentId like "deploy-{account}-*"']
    for field in ("approvalId", "confirmApprovalId"):
        if field in props:
            conditions.append(f"context.input.{field} != \"\"" if field in required else f"context.input has {field}")
    if "region" in props:
        alternatives = " || ".join(f'context.input.region == "{r}"' for r in regions)
        conditions.append(f"({alternatives})" if "region" in required else
                          f"(!(context.input has region) || {alternatives})")
    when = " &&\n  ".join(conditions)
    return (f"// {spec.risk} tool {name}\n"
            f"permit (\n  principal is AgentCore::OAuthUser,\n"
            f'  action == AgentCore::Action::"{spec.target}___{name}",\n'
            f'  resource == AgentCore::Gateway::"{arn}"\n)\nwhen {{\n  {when}\n}};')


def stage_policies(stage: str, *, gateway_arn: str) -> list[str]:
    if stage not in STAGE_CLOSED_TARGETS:
        raise ValueError(f"unknown stage: {stage!r}")
    arn = _check_arn(gateway_arn)
    return [f'// release stage {stage}: {target} closed\n'
            f'forbid (principal, action in AgentCore::Action::"{target}", resource == AgentCore::Gateway::"{arn}");'
            for target in STAGE_CLOSED_TARGETS[stage]]


def policy_set(stage: str, *, gateway_arn: str, account_id: str, allowed_regions: Iterable[str]) -> list[str]:
    """All statements in force for a release stage: one permit per tool plus the stage forbids."""
    regions = list(allowed_regions)
    tools = [tool_policy(n, gateway_arn=gateway_arn, account_id=account_id, allowed_regions=regions)
             for n in sorted(CATALOG)]
    return tools + stage_policies(stage, gateway_arn=gateway_arn)


assert set(TARGETS.values()) >= {t for ts in STAGE_CLOSED_TARGETS.values() for t in ts}
