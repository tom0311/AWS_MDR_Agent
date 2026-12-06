"""Property 21: plan findings must carry tool evidence.

Validates: Requirements 10.3, 10.9
"""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from agent.plan.schema import ToolCallRecord, validate_plan

_IDS = st.text(alphabet="abcdef0123456789", min_size=1, max_size=6)


@st.composite
def _scenario(draw):
    ids = draw(st.lists(_IDS, min_size=0, max_size=6, unique=True))
    calls = [
        ToolCallRecord(i, "tool", draw(st.sampled_from(["READ", "READ", "CHANGE", "DESTRUCTIVE"])), draw(st.booleans()))
        for i in ids
    ]
    pool = ids + ["zz-unknown", "yy-unknown"]
    findings = draw(st.lists(st.fixed_dictionaries({
        "item": st.text(max_size=10),
        "status": st.sampled_from(["ok", "gap", "unknown"]),
        "evidence": st.lists(st.sampled_from(pool), max_size=3),
    }), max_size=4))
    return calls, findings


def _oracle(calls, findings) -> bool:
    good = {c.call_id for c in calls if c.risk == "READ" and c.ok}
    return all(f["evidence"] and all(e in good for e in f["evidence"]) for f in findings)


@settings(max_examples=150, deadline=None)
@given(_scenario(), st.text(max_size=20))
def test_findings_accepted_iff_every_evidence_is_a_successful_read_call_this_turn(scenario, summary):
    calls, findings = scenario
    output = {"summary": summary, "findings": findings}
    assert (validate_plan(output, calls) == []) == _oracle(calls, findings)


@settings(max_examples=150, deadline=None)
@given(_scenario())
def test_no_read_call_rejects_any_non_empty_findings(scenario):
    calls, findings = scenario
    calls = [c for c in calls if c.risk != "READ"]
    if findings:
        out = validate_plan({"summary": "s", "findings": findings}, calls)
        assert out != []
        assert "FINDINGS_WITHOUT_READ" in out
