"""Release phase state (tasks 24.4, 24.5): validation, read path, write path."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from agent.release import ReleaseStage, lower, parse_state, validate_release_state

P = lambda i, p: {"internalAccount": i, "pilotAccount": p}  # noqa: E731
ALL_PASSED = {ph: P("passed", "passed") for ph in ("SHADOW", "APPROVED_CHANGE", "FULL_PHASE_DEPLOYMENT",
                                                   "DESTRUCTIVE_OPERATIONS")}


@pytest.mark.parametrize("phase,gates,expected", [
    ("SHADOW", {}, (True, "SHADOW", None)),
    ("APPROVED_CHANGE", {}, (True, "APPROVED_CHANGE", None)),
    ("DESTRUCTIVE_OPERATIONS", ALL_PASSED, (True, "DESTRUCTIVE_OPERATIONS", None)),
    ("DESTRUCTIVE_OPERATIONS", {}, (False, "FULL_PHASE_DEPLOYMENT", "DESTRUCTIVE_GATES_INCOMPLETE")),
    ("DESTRUCTIVE_OPERATIONS", {"DESTRUCTIVE_OPERATIONS": P("passed", "pending")},
     (False, "FULL_PHASE_DEPLOYMENT", "DESTRUCTIVE_GATES_INCOMPLETE")),
    ("DESTRUCTIVE_OPERATIONS", {"DESTRUCTIVE_OPERATIONS": P("failed", "passed")},
     (False, "FULL_PHASE_DEPLOYMENT", "GATE_ORDER_VIOLATION")),
    ("FULL_PHASE_DEPLOYMENT", {"APPROVED_CHANGE": P("pending", "passed")},
     (False, "SHADOW", "GATE_ORDER_VIOLATION")),
    ("bogus", {}, (False, "SHADOW", "UNKNOWN_PHASE")),
    (None, {}, (False, "SHADOW", "UNKNOWN_PHASE")),
])
def test_validate_release_state(phase, gates, expected):
    d = validate_release_state(phase, gates)
    assert (d.valid, d.effective_phase, d.reason) == expected


def test_parse_state_is_tolerant():
    assert parse_state('{"current_release_phase": "SHADOW", "gates": {}}') == ("SHADOW", {})
    assert parse_state("not json") == (None, {})
    assert parse_state('["x"]') == (None, {})
    assert parse_state(None) == (None, {})


def test_lower():
    assert lower("DESTRUCTIVE_OPERATIONS", "APPROVED_CHANGE") == "APPROVED_CHANGE"
    assert lower("x", "DESTRUCTIVE_OPERATIONS") == "SHADOW"


def _stage(value, deployed, **kw):
    seen = []
    rs = ReleaseStage(lambda: value, deployed, on_mismatch=lambda *a: seen.append(a), **kw)
    return rs, seen


def test_read_path_invalid_destructive_runs_as_full_phase_and_reports():
    rs, seen = _stage(json.dumps({"current_release_phase": "DESTRUCTIVE_OPERATIONS", "gates": {}}),
                      "DESTRUCTIVE_OPERATIONS")
    assert rs.current() == "FULL_PHASE_DEPLOYMENT"
    assert seen and seen[0][2] == "DESTRUCTIVE_GATES_INCOMPLETE"


def test_read_path_never_exceeds_deployed_stage():
    rs, seen = _stage(json.dumps({"current_release_phase": "DESTRUCTIVE_OPERATIONS", "gates": ALL_PASSED}), "SHADOW")
    assert rs.current() == "SHADOW" and seen


def test_read_path_matching_state_is_quiet():
    rs, seen = _stage(json.dumps({"current_release_phase": "APPROVED_CHANGE", "gates": {}}), "APPROVED_CHANGE")
    assert rs.current() == "APPROVED_CHANGE" and seen == []


def test_read_path_unreadable_parameter_is_shadow():
    def boom():
        raise RuntimeError("AccessDenied")

    assert ReleaseStage(boom, "DESTRUCTIVE_OPERATIONS", on_mismatch=lambda *a: None).current() == "SHADOW"


def test_read_path_caches_for_ttl():
    calls = []
    now = [0.0]

    def fetch():
        calls.append(1)
        return json.dumps({"current_release_phase": "SHADOW"})

    rs = ReleaseStage(fetch, "SHADOW", ttl=60, clock=lambda: now[0], on_mismatch=lambda *a: None)
    rs.current(), rs.current()
    now[0] = 61
    rs.current()
    assert len(calls) == 2


def test_mismatch_metric_is_emf(capsys):
    from agent.release import emit_mismatch

    emit_mismatch("DESTRUCTIVE_OPERATIONS", "FULL_PHASE_DEPLOYMENT", "DESTRUCTIVE_GATES_INCOMPLETE")
    line = json.loads(capsys.readouterr().out)
    assert line["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "MDR/Release" and line["StageMismatch"] == 1


# ── write path ──────────────────────────────────────────────────────────────

def _set_phase(argv):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "set_phase", Path(__file__).resolve().parents[2] / "scripts" / "release" / "set_phase.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ssm = MagicMock()
    return mod.main(argv, ssm=ssm), ssm


def test_write_path_refuses_invalid_state():
    code, ssm = _set_phase(["--phase", "DESTRUCTIVE_OPERATIONS", "--gates", "{}"])
    assert code == 2 and not ssm.put_parameter.called


def test_write_path_writes_valid_state():
    code, ssm = _set_phase(["--phase", "DESTRUCTIVE_OPERATIONS", "--gates", json.dumps(ALL_PASSED)])
    assert code == 0
    kwargs = ssm.put_parameter.call_args.kwargs
    assert kwargs["Name"] == "/mdr/release/current_release_phase"
    assert json.loads(kwargs["Value"])["current_release_phase"] == "DESTRUCTIVE_OPERATIONS"
