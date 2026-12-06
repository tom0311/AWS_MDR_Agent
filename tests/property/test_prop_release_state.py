"""Property 29: DESTRUCTIVE_OPERATIONS with incomplete gates is invalid (task 24.6).

Validates: Requirements 15.4, 15.5
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.release import PHASES, ReleaseStage, validate_release_state

gate_value = st.sampled_from(["passed", "pending", "failed", "bogus", None])
gates = st.dictionaries(st.sampled_from(PHASES), st.fixed_dictionaries(
    {"internalAccount": gate_value, "pilotAccount": gate_value}), max_size=4)


@settings(max_examples=300)
@given(phase=st.one_of(st.sampled_from(PHASES), st.text(max_size=10)), gates=gates)
def test_destructive_needs_both_gates_and_effective_is_never_higher(phase, gates):
    d = validate_release_state(phase, gates)
    if phase == "DESTRUCTIVE_OPERATIONS":
        g = gates.get(phase, {})
        complete = g.get("internalAccount") == "passed" and g.get("pilotAccount") == "passed"
        if not complete:
            assert not d.valid and d.effective_phase != "DESTRUCTIVE_OPERATIONS"
    if phase in PHASES:
        assert PHASES.index(d.effective_phase) <= PHASES.index(phase)
    else:
        assert not d.valid and d.effective_phase == "SHADOW"
    if d.valid:
        assert d.effective_phase == phase and d.reason is None
    for p, g in gates.items():
        if p in PHASES and phase in PHASES and PHASES.index(p) <= PHASES.index(phase):
            if g.get("pilotAccount") == "passed" and g.get("internalAccount") != "passed":
                assert not d.valid


@given(phase=st.sampled_from(PHASES), gates=gates, deployed=st.sampled_from(PHASES))
def test_runtime_never_exposes_destructive_without_complete_gates(phase, gates, deployed):
    import json

    stage = ReleaseStage(lambda: json.dumps({"current_release_phase": phase, "gates": gates}), deployed,
                         on_mismatch=lambda *a: None).current()
    if not validate_release_state(phase, gates).valid or deployed != "DESTRUCTIVE_OPERATIONS":
        assert stage != "DESTRUCTIVE_OPERATIONS" or (deployed == "DESTRUCTIVE_OPERATIONS"
                                                     and validate_release_state(phase, gates).valid)
    assert PHASES.index(stage) <= PHASES.index(deployed)
