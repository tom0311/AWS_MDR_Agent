"""Property 14: Arguments_Hash 规范化 (task 20.2).

Validates: Requirements 11.2, 12.3
"""

from __future__ import annotations

import random

from hypothesis import given, settings
from hypothesis import strategies as st

from tools.audit import APPROVAL_FIELDS, arguments_hash

KEYS = st.text(alphabet="abcdefghijklmnop", min_size=1, max_size=6).filter(lambda k: k not in APPROVAL_FIELDS)
SCALARS = st.one_of(st.text(max_size=12), st.integers(-1000, 1000), st.booleans(), st.none())
VALUES = st.recursive(SCALARS, lambda c: st.lists(c, max_size=3) | st.dictionaries(KEYS, c, max_size=3),
                      max_leaves=8)
ARGS = st.dictionaries(KEYS, VALUES, min_size=1, max_size=6)
APPROVAL_VALUES = st.dictionaries(st.sampled_from(sorted(APPROVAL_FIELDS)), st.text(max_size=20), max_size=3)


@settings(max_examples=50, deadline=None)
@given(ARGS, st.randoms(use_true_random=False))
def test_hash_ignores_key_order(args, rnd: random.Random):
    items = list(args.items())
    rnd.shuffle(items)
    assert arguments_hash(dict(items)) == arguments_hash(args)


@settings(max_examples=50, deadline=None)
@given(ARGS, APPROVAL_VALUES)
def test_hash_ignores_approval_fields(args, extra):
    assert arguments_hash({**args, **extra}) == arguments_hash(args)


@settings(max_examples=50, deadline=None)
@given(ARGS, st.data())
def test_hash_changes_when_any_value_changes(args, data):
    key = data.draw(st.sampled_from(sorted(args)))
    new = data.draw(VALUES.filter(lambda v: v != args[key] or type(v) is not type(args[key])))
    changed = {**args, key: new}
    if changed == args and repr(changed) == repr(args):
        return
    assert arguments_hash(changed) != arguments_hash(args)


@settings(max_examples=50, deadline=None)
@given(ARGS, KEYS)
def test_hash_changes_when_key_added(args, key):
    if key in args:
        return
    assert arguments_hash({**args, key: 1}) != arguments_hash(args)


@settings(max_examples=50, deadline=None)
@given(st.text(alphabet="abc", min_size=1, max_size=5), st.sampled_from([" ", "\t", "\n"]))
def test_strings_are_not_trimmed(value, ws):
    base = {"k": value}
    assert arguments_hash({"k": ws + value}) != arguments_hash(base)
    assert arguments_hash({"k": value + ws}) != arguments_hash(base)
