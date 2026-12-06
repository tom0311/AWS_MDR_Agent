"""Property 12: 凭证脱敏 (task 2.3).

Validates: Requirements 13.1, 13.2
"""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.redaction import REDACTED, redact

from .strategies import credential_values, safe_keys, safe_text, sensitive_keys


def _embed(secret: str):
    """Strategy: a nested structure with ``secret`` placed at a random position."""
    leaf = st.one_of(
        st.just(secret),
        safe_text.map(lambda t: f"{t} {secret} {t}"),
        sensitive_keys.map(lambda k: {k: secret}),
    )
    return st.recursive(
        leaf,
        lambda children: st.one_of(
            st.lists(st.one_of(children, safe_text), min_size=1, max_size=4).map(lambda xs: xs + []),
            st.dictionaries(safe_keys, st.one_of(children, safe_text), min_size=1, max_size=4).flatmap(
                lambda d: children.map(lambda c: {**d, "nested": c})
            ),
        ),
        max_leaves=8,
    )


@settings(max_examples=150)
@given(st.data(), credential_values)
def test_redact_removes_embedded_credentials(data, secret: str) -> None:
    structure = data.draw(_embed(secret))
    out = redact(structure)
    assert secret not in json.dumps(out, ensure_ascii=False, default=str)


@settings(max_examples=150)
@given(st.recursive(
    st.one_of(safe_text, st.integers(), st.booleans(), st.none()),
    lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(safe_keys, c, max_size=4)),
    max_leaves=10,
))
def test_non_sensitive_data_unchanged(structure) -> None:
    assert redact(structure) == structure


@settings(max_examples=150)
@given(st.data(), credential_values)
def test_redact_idempotent(data, secret: str) -> None:
    once = redact(data.draw(_embed(secret)))
    assert redact(once) == once


@settings(max_examples=100)
@given(sensitive_keys, st.one_of(safe_text, st.integers(), st.lists(safe_text, max_size=3)))
def test_sensitive_key_values_always_replaced(key: str, value) -> None:
    assert redact({key: value}) == {key: REDACTED}
