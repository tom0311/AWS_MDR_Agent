from __future__ import annotations

import copy

import pytest

from agent.plan.schema import PLAN_SCHEMA, ToolCallRecord, validate_plan

READ_OK = ToolCallRecord("c1", "get_deployment_status", "READ", True)
READ_FAIL = ToolCallRecord("c2", "get_compliance_scores", "READ", False)
CHANGE_OK = ToolCallRecord("c3", "deploy_phase", "CHANGE", True)
CALLS = [READ_OK, READ_FAIL, CHANGE_OK]


def finding(evidence, status="gap"):
    return {"item": "P3", "status": status, "evidence": evidence}


def out(**kw):
    return {"summary": "s", **kw}


def test_valid_output_with_read_evidence_and_plan():
    o = out(findings=[finding(["c1"])],
            plan=[{"step": "deploy", "tool": "deploy_phase", "args": {"phase": "P3"},
                   "risk": "CHANGE", "requiresApproval": True}])
    assert validate_plan(o, CALLS) == []


def test_summary_only_is_valid_without_calls():
    assert validate_plan(out(), []) == []
    assert validate_plan(out(findings=[]), []) == []


@pytest.mark.parametrize("bad", [
    {},
    {"summary": 1},
    {"summary": "s", "extra": 1},
    {"summary": "s", "findings": [{"item": "x", "status": "bad", "evidence": ["c1"]}]},
    {"summary": "s", "findings": [{"item": "x", "status": "ok"}]},
    {"summary": "s", "findings": [{"item": "x", "status": "ok", "evidence": [""]}]},
    {"summary": "s", "plan": [{"step": "a", "tool": "deploy_phase", "args": [], "risk": "CHANGE",
                               "requiresApproval": True}]},
    {"summary": "s", "plan": [{"step": "a", "tool": "deploy_phase", "args": {}, "risk": "CHANGE",
                               "requiresApproval": "yes"}]},
])
def test_schema_failures(bad):
    assert validate_plan(bad, CALLS) == ["SCHEMA_INVALID"]


def test_non_dict_output():
    assert validate_plan([], CALLS) == ["SCHEMA_INVALID"]  # type: ignore[arg-type]


def test_empty_evidence():
    assert "EVIDENCE_EMPTY" in validate_plan(out(findings=[finding([])]), CALLS)


def test_unknown_evidence_id():
    assert validate_plan(out(findings=[finding(["nope"])]), CALLS) == ["EVIDENCE_UNKNOWN_CALL"]


def test_evidence_from_previous_turn_is_unknown():
    assert validate_plan(out(findings=[finding(["c1"])]), []) == ["FINDINGS_WITHOUT_READ", "EVIDENCE_UNKNOWN_CALL"]


def test_evidence_non_read_call():
    assert validate_plan(out(findings=[finding(["c3"])]), CALLS) == ["EVIDENCE_NOT_READ"]


def test_evidence_failed_call():
    assert validate_plan(out(findings=[finding(["c2"])]), CALLS) == ["EVIDENCE_CALL_FAILED"]


def test_findings_without_any_read_call():
    codes = validate_plan(out(findings=[finding(["c3"])]), [CHANGE_OK])
    assert "FINDINGS_WITHOUT_READ" in codes and "EVIDENCE_NOT_READ" in codes


def test_one_good_ref_does_not_excuse_a_bad_one():
    assert validate_plan(out(findings=[finding(["c1", "nope"])]), CALLS) == ["EVIDENCE_UNKNOWN_CALL"]


def step(tool, risk, approval):
    return {"step": "x", "tool": tool, "args": {}, "risk": risk, "requiresApproval": approval}


def test_plan_unknown_tool():
    assert validate_plan(out(plan=[step("rm_rf", "READ", False)]), []) == ["PLAN_UNKNOWN_TOOL"]


def test_plan_risk_mismatch():
    assert validate_plan(out(plan=[step("deploy_phase", "READ", True)]), []) == ["PLAN_RISK_MISMATCH"]


@pytest.mark.parametrize("tool,risk", [("deploy_phase", "CHANGE"), ("cleanup_mdr_resources", "DESTRUCTIVE")])
def test_write_steps_require_approval(tool, risk):
    assert validate_plan(out(plan=[step(tool, risk, False)]), []) == ["APPROVAL_NOT_REQUIRED"]
    assert validate_plan(out(plan=[step(tool, risk, True)]), []) == []


def test_read_step_without_approval_ok():
    assert validate_plan(out(plan=[step("get_deployment_status", "READ", False)]), []) == []


def test_duplicate_call_ids_are_judged_conservatively():
    calls = [ToolCallRecord("d", "a", "READ", True), ToolCallRecord("d", "b", "READ", False)]
    assert validate_plan(out(findings=[finding(["d"])]), calls) == ["EVIDENCE_CALL_FAILED"]


def test_schema_constant_not_mutated():
    snapshot = copy.deepcopy(PLAN_SCHEMA)
    validate_plan(out(findings=[finding(["c1"])]), CALLS)
    assert PLAN_SCHEMA == snapshot
