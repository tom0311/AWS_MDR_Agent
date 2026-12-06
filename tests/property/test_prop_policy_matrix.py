"""Property 19: Policy layer allows a call iff role, Target, approval IDs and stage all permit it."""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from tests.policy.cedar_harness import ACCOUNT, is_allowed, policies_for
from tools.catalog import CATALOG

ROLE_RANK = {"MdrViewer": 1, "MdrOperator": 2, "MdrAdmin": 3}
MIN_RANK = {"mdr-read-tools": 1, "mdr-change-tools": 2, "mdr-destructive-tools": 3}
STAGE_CLOSED = {"shadow": {"mdr-change-tools", "mdr-destructive-tools"},
                "change": {"mdr-destructive-tools"}, "none": set()}
STAGE_NAME = {"shadow": "SHADOW", "change": "APPROVED_CHANGE", "none": "DESTRUCTIVE_OPERATIONS"}
TOOL_BY_TARGET = {t: next(s.name for s in CATALOG.values() if s.target == t) for t in MIN_RANK}
POLICIES = {k: policies_for(v) for k, v in STAGE_NAME.items()}


def expected(role, target, has_approval, has_confirm, stage):
    if target is None:
        return False
    if target in STAGE_CLOSED[stage]:
        return False
    if role not in ROLE_RANK or ROLE_RANK[role] < MIN_RANK[target]:
        return False
    if target == "mdr-read-tools":
        return True
    if not has_approval:
        return False
    return has_confirm if target == "mdr-destructive-tools" else True


@settings(max_examples=100, deadline=None)
@given(role=st.sampled_from(["MdrViewer", "MdrOperator", "MdrAdmin", None, "Other"]),
       target=st.sampled_from(["mdr-read-tools", "mdr-change-tools", "mdr-destructive-tools", None]),
       has_approval=st.booleans(), has_confirm=st.booleans(),
       stage=st.sampled_from(["shadow", "change", "none"]))
def test_policy_matrix(role, target, has_approval, has_confirm, stage):
    args = {"deploymentId": f"deploy-{ACCOUNT}-us-east-1"}
    if has_approval:
        args["approvalId"] = "a-1"
    if has_confirm:
        args["confirmApprovalId"] = "c-1"
    tool = TOOL_BY_TARGET.get(target, "unknown_tool")
    got = is_allowed(POLICIES[stage], role=role, target=target, tool=tool, args=args)
    assert got is expected(role, target, has_approval, has_confirm, stage)
