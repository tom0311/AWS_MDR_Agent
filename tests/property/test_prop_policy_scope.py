"""Property 20 (Policy layer): foreign account or disallowed region is denied for every role and approval set."""

from __future__ import annotations

from hypothesis import assume, given, settings, strategies as st

from tests.policy.cedar_harness import ACCOUNT, REGIONS, is_allowed, policies_for

POLICIES = {s: policies_for(s) for s in ("SHADOW", "APPROVED_CHANGE", "DESTRUCTIVE_OPERATIONS")}
TOOLS = {"mdr-read-tools": "get_deployment_status", "mdr-change-tools": "deploy_phase",
         "mdr-destructive-tools": "reset_deployment_state"}
ROLES = st.sampled_from(["MdrViewer", "MdrOperator", "MdrAdmin", None, "Other"])
TARGETS = st.sampled_from(list(TOOLS))
STAGES = st.sampled_from(list(POLICIES))
APPROVALS = st.fixed_dictionaries({}, optional={"approvalId": st.just("a"), "confirmApprovalId": st.just("c")})
REGION_ST = st.sampled_from(["us-east-1", "us-west-2", "eu-west-1", "ap-southeast-1", "cn-north-1"])


@settings(max_examples=100, deadline=None)
@given(role=ROLES, target=TARGETS, stage=STAGES, approvals=APPROVALS,
       account=st.from_regex(r"\d{12}", fullmatch=True), region=REGION_ST)
def test_foreign_account_always_denied(role, target, stage, approvals, account, region):
    assume(account != ACCOUNT)
    args = {**approvals, "deploymentId": f"deploy-{account}-{region}"}
    assert not is_allowed(POLICIES[stage], role=role, target=target, tool=TOOLS[target], args=args)


@settings(max_examples=100, deadline=None)
@given(role=ROLES, target=TARGETS, stage=STAGES, approvals=APPROVALS,
       region=st.one_of(REGION_ST, st.from_regex(r"[a-z]{2}-[a-z]{4,9}-\d", fullmatch=True)))
def test_disallowed_region_always_denied(role, target, stage, approvals, region):
    assume(region not in REGIONS)
    args = {**approvals, "deploymentId": f"deploy-{ACCOUNT}-us-east-1", "region": region}
    assert not is_allowed(POLICIES[stage], role=role, target=target, tool=TOOLS[target], args=args)
