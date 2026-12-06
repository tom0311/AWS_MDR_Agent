"""Per-tool generated policies (spike S4 outcome): behaviour checked locally with cedarpy."""

from __future__ import annotations

import cedarpy
import pytest

from infra.policy.generate import ROLES_BY_RISK, policy_set, tool_policy
from tests.policy.cedar_harness import ACCOUNT, GATEWAY_ARN, OTHER_ACCOUNT, REGIONS, is_allowed
from tools.catalog import CATALOG

KW = dict(gateway_arn=GATEWAY_ARN, account_id=ACCOUNT, allowed_regions=REGIONS)
DEP = f"deploy-{ACCOUNT}-us-east-1"


def args_for(name):
    a = {"deploymentId": DEP}
    props = CATALOG[name].input_schema["properties"]
    for f in ("approvalId", "confirmApprovalId"):
        if f in props:
            a[f] = "appr-12345678"
    if "region" in props:
        a["region"] = "us-east-1"
    return a


def allowed(stage, role, name, args):
    return is_allowed("\n".join(policy_set(stage, **KW)), role=role, target=CATALOG[name].target, tool=name,
                      args=args)


def test_one_permit_per_tool_and_all_parse():
    texts = policy_set("DESTRUCTIVE_OPERATIONS", **KW)
    assert len(texts) == len(CATALOG)
    for t in texts:
        assert cedarpy.format_policies(t)


@pytest.mark.parametrize("name", sorted(CATALOG))
@pytest.mark.parametrize("role", ["MdrViewer", "MdrOperator", "MdrAdmin", None, "Root"])
def test_role_matrix(name, role):
    expected = role in ROLES_BY_RISK[CATALOG[name].risk]
    assert allowed("DESTRUCTIVE_OPERATIONS", role, name, args_for(name)) is expected


@pytest.mark.parametrize("name", sorted(CATALOG))
def test_foreign_account_denied(name):
    a = {**args_for(name), "deploymentId": f"deploy-{OTHER_ACCOUNT}-us-east-1"}
    assert not allowed("DESTRUCTIVE_OPERATIONS", "MdrAdmin", name, a)


@pytest.mark.parametrize("name", sorted(n for n, s in CATALOG.items() if s.risk != "READ"))
def test_missing_or_empty_approval_denied(name):
    for f in ("approvalId", "confirmApprovalId"):
        if f in args_for(name):
            assert not allowed("DESTRUCTIVE_OPERATIONS", "MdrAdmin", name, {**args_for(name), f: ""})
            a = dict(args_for(name)); a.pop(f)
            assert not allowed("DESTRUCTIVE_OPERATIONS", "MdrAdmin", name, a)


def test_region_only_where_declared():
    assert "region" not in tool_policy("check_prerequisites", **KW)
    assert not allowed("DESTRUCTIVE_OPERATIONS", "MdrAdmin", "initialize_target_account",
                       {**args_for("initialize_target_account"), "region": "eu-central-1"})


@pytest.mark.parametrize("stage,open_risks", [("SHADOW", {"READ"}), ("APPROVED_CHANGE", {"READ", "CHANGE"}),
                                              ("FULL_PHASE_DEPLOYMENT", {"READ", "CHANGE"}),
                                              ("DESTRUCTIVE_OPERATIONS", {"READ", "CHANGE", "DESTRUCTIVE"})])
def test_stages(stage, open_risks):
    for name, spec in CATALOG.items():
        assert allowed(stage, "MdrAdmin", name, args_for(name)) is (spec.risk in open_risks), (stage, name)


def test_unregistered_tool_denied():
    assert not is_allowed("\n".join(policy_set("DESTRUCTIVE_OPERATIONS", **KW)), role="MdrAdmin",
                          target="mdr-read-tools", tool="drop_everything", args={"deploymentId": DEP})
