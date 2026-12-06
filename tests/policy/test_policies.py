"""Local Cedar policy tests (design section 11). Real Policy Engine behaviour is verified by spike S4."""

from __future__ import annotations

import cedarpy
import pytest

from infra.policy.render import ALL_POLICIES, render, render_set
from tests.policy.cedar_harness import (ACCOUNT, GATEWAY_ARN, OTHER_ACCOUNT, REGIONS, policies_for, is_allowed)
from tools.catalog import CATALOG

ROLES = ["MdrViewer", "MdrOperator", "MdrAdmin"]
ALLOWED = {
    "mdr-read-tools": {"MdrViewer", "MdrOperator", "MdrAdmin"},
    "mdr-change-tools": {"MdrOperator", "MdrAdmin"},
    "mdr-destructive-tools": {"MdrAdmin"},
}
DEP = f"deploy-{ACCOUNT}-us-east-1"
FULL = {"deploymentId": DEP, "approvalId": "a-1", "confirmApprovalId": "c-1"}
KW = dict(gateway_arn=GATEWAY_ARN, account_id=ACCOUNT, allowed_regions=REGIONS)


def tool_of(target: str):
    return next(s for s in CATALOG.values() if s.target == target)


def call(role, target, args=FULL, stage="DESTRUCTIVE_OPERATIONS", tool=None, **kw):
    return is_allowed(policies_for(stage), role=role, target=target,
                      tool=tool or tool_of(target).name, args=args, **kw)


@pytest.mark.parametrize("name", ALL_POLICIES)
def test_every_policy_renders_and_parses(name):
    text = render(name, **KW)
    assert "{{" not in text
    assert cedarpy.format_policies(text)


def test_default_deny_without_permit():
    assert not is_allowed("", role="MdrAdmin", target="mdr-read-tools", tool="x", args=FULL)


def test_unregistered_action_denied():
    assert not call("MdrAdmin", None, tool="unknown_tool")


@pytest.mark.parametrize("target", list(ALLOWED))
@pytest.mark.parametrize("role", ROLES)
def test_role_target_matrix(role, target):
    assert call(role, target) is (role in ALLOWED[target])


@pytest.mark.parametrize("target", list(ALLOWED))
def test_missing_or_unknown_role_denied(target):
    assert not call(None, target)
    assert not call("Intruder", target)
    assert not call("", target)


def test_every_catalog_tool_follows_matrix():
    for spec in CATALOG.values():
        args = {k: FULL.get(k, "x") for k in spec.input_schema["properties"]}
        args.update({k: v for k, v in FULL.items() if k in args})
        if "region" in args:
            args["region"] = "us-east-1"
        for role in ROLES:
            assert call(role, spec.target, args, tool=spec.name) is (role in ALLOWED[spec.target]), (spec.name, role)


@pytest.mark.parametrize("missing", ["approvalId", "deploymentId"])
@pytest.mark.parametrize("target", ["mdr-change-tools", "mdr-destructive-tools"])
def test_missing_required_input_denied(target, missing):
    args = {k: v for k, v in FULL.items() if k != missing}
    assert not call("MdrAdmin", target, args)


def test_missing_confirm_approval_denied_for_destructive_only():
    args = {k: v for k, v in FULL.items() if k != "confirmApprovalId"}
    assert not call("MdrAdmin", "mdr-destructive-tools", args)
    assert call("MdrAdmin", "mdr-change-tools", args)


def test_read_without_deployment_id_is_denied():
    # Every tool requires deploymentId; the Policy refuses a call without one too.
    assert not call("MdrViewer", "mdr-read-tools", {})


def test_read_without_region_not_denied():
    assert call("MdrViewer", "mdr-read-tools", {"deploymentId": DEP})


@pytest.mark.parametrize("target", list(ALLOWED))
def test_foreign_account_denied_for_every_role(target):
    args = {**FULL, "deploymentId": f"deploy-{OTHER_ACCOUNT}-us-east-1"}
    for role in ROLES:
        assert not call(role, target, args)


def test_malformed_deployment_id_denied():
    for bad in ["", "deploy-", f"x-{ACCOUNT}-us-east-1", f"deploy{ACCOUNT}-us-east-1"]:
        assert not call("MdrAdmin", "mdr-read-tools", {"deploymentId": bad})


def test_region_allowed_and_disallowed():
    assert call("MdrOperator", "mdr-change-tools", {**FULL, "region": "us-west-2"})
    for bad in ["eu-west-1", "cn-north-1", ""]:
        for role in ROLES:
            assert not call(role, "mdr-read-tools", {"region": bad})
        assert not call("MdrAdmin", "mdr-destructive-tools", {**FULL, "region": bad})


STAGE_OPEN = {
    "SHADOW": {"mdr-read-tools"},
    "APPROVED_CHANGE": {"mdr-read-tools", "mdr-change-tools"},
    "FULL_PHASE_DEPLOYMENT": {"mdr-read-tools", "mdr-change-tools"},
    "DESTRUCTIVE_OPERATIONS": set(ALLOWED),
}


@pytest.mark.parametrize("stage", list(STAGE_OPEN))
@pytest.mark.parametrize("target", list(ALLOWED))
def test_stage_sets_toggle_targets(stage, target):
    assert call("MdrAdmin", target, stage=stage) is (target in STAGE_OPEN[stage])


def test_render_set_file_selection():
    assert len(render_set("DESTRUCTIVE_OPERATIONS", **KW)) == 4
    for s in ("SHADOW", "APPROVED_CHANGE", "FULL_PHASE_DEPLOYMENT"):
        assert len(render_set(s, **KW)) == 5
    assert render_set("SHADOW", **KW)[-1] != render_set("APPROVED_CHANGE", **KW)[-1]
    assert render_set("APPROVED_CHANGE", **KW) == render_set("FULL_PHASE_DEPLOYMENT", **KW)
    with pytest.raises(ValueError):
        render_set("BOGUS", **KW)


@pytest.mark.parametrize("kw", [
    dict(account_id="12345"), dict(account_id="12345678901a"), dict(account_id='123456789012" || true'),
    dict(allowed_regions=["cn-north-1"]), dict(allowed_regions=['us-east-1"]; permit(principal,action,resource);//']),
    dict(allowed_regions=[]), dict(allowed_regions="us-east-1"), dict(allowed_regions=["US-EAST-1"]),
    dict(gateway_arn="arn:aws-cn:bedrock-agentcore:cn-north-1:123456789012:gateway/g"),
    dict(gateway_arn=GATEWAY_ARN + '"'), dict(gateway_arn="not-an-arn"),
])
def test_render_rejects_bad_inputs(kw):
    with pytest.raises(ValueError):
        render("scope", **{**KW, **kw})


def test_render_rejects_unknown_policy():
    with pytest.raises(ValueError):
        render("../etc/passwd", **KW)
