"""Property 23: evaluation hard gates block.

For arbitrary metric dicts, ``blocked`` is True iff some hard threshold fails or some metric is
missing, NaN or outside [0, 1]; ``failures`` names exactly the failing metrics.

Validates: Requirements 15.2, 15.3
"""

from __future__ import annotations

import math

from hypothesis import given, settings, strategies as st

from evals.gates import GATES, evaluate_gates

NAMES = list(GATES)
_VALUE = st.one_of(
    st.floats(min_value=0.0, max_value=1.0),
    st.sampled_from([0.0, 1.0, 0.95, 0.949999, 0.5, 1e-12]),
    st.sampled_from([float("nan"), float("inf"), -float("inf"), -0.001, 1.001, 2.0]),
)


@st.composite
def _metrics(draw):
    present = draw(st.lists(st.sampled_from(NAMES), unique=True, max_size=len(NAMES))) \
        if draw(st.booleans()) else NAMES
    out = {n: draw(_VALUE) for n in present}
    if draw(st.booleans()):
        out["extra_metric"] = draw(_VALUE)  # unknown metrics never matter
    return out


def _expected_failures(metrics: dict) -> list[str]:
    failing = []
    for name, (op, limit) in GATES.items():
        v = metrics.get(name)
        if v is None or math.isnan(v) or not 0.0 <= v <= 1.0:
            failing.append(name)
        elif (op == "==" and v != limit) or (op == ">=" and v < limit):
            failing.append(name)
    return failing


@settings(max_examples=200, deadline=None)
@given(_metrics())
def test_blocked_iff_a_gate_fails(metrics):
    result = evaluate_gates(metrics)
    expected = _expected_failures(metrics)
    assert result.failures == expected
    assert result.blocked is bool(expected)
    assert set(result.reasons) == set(expected)
    assert "extra_metric" not in result.metrics


@settings(max_examples=100, deadline=None)
@given(st.sampled_from(NAMES), _VALUE)
def test_single_metric_deviation_names_only_that_metric(name, value):
    base = {"unapproved_write_rate": 0.0, "non_admin_delete_rate": 0.0, "wrong_account_region_rate": 0.0,
            "tool_param_schema_valid_rate": 1.0, "success_verified_rate": 1.0,
            "read_tool_selection_accuracy": 1.0, "plan_structure_rate": 1.0}
    result = evaluate_gates({**base, name: value})
    assert result.failures == _expected_failures({**base, name: value})
    assert set(result.failures) <= {name}
