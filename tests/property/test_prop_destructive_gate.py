"""Property 27: destructive completion gate (task 22.6).

Validates: Requirements 12.6, 12.7
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.services import destructive as d

STACKS = ["MDR-CrossAccount-Role", "mdr-asr-orchestrator", "mdr-foundation", "mdr-routing"]
RESULTS = ["deleted", "not_found", "remaining", "unverified"]

manifests = st.lists(st.sampled_from(STACKS), min_size=1, max_size=4, unique=True).map(
    lambda ids: sorted(({"type": d.STACK, "id": i} for i in ids), key=d.entry_key))


@settings(max_examples=200)
@given(manifest=manifests, data=st.data(), attempts=st.integers(0, 5), max_attempts=st.integers(1, 4),
       current=st.sampled_from(["RUNNING", "VERIFYING"]))
def test_completed_only_when_every_entry_is_conclusive(manifest, data, attempts, max_attempts, current):
    keys = [d.entry_key(e) for e in manifest]
    covered = data.draw(st.lists(st.sampled_from(keys), unique=True))
    verifications = {k: data.draw(st.sampled_from(RESULTS)) for k in covered}
    status = d.next_destructive_status(current, verifications, manifest, attempts=attempts, max_attempts=max_attempts)

    complete = set(verifications) == set(keys) and "unverified" not in verifications.values()
    assert (status == "COMPLETED") is complete
    if not complete:
        assert status == ("FAILED" if attempts >= max_attempts else "VERIFYING")

    remaining = d.remaining_entries(manifest, verifications)
    assert isinstance(remaining, list) and all(r["manualSteps"] for r in remaining)
    if status == "COMPLETED":
        assert {(r["type"], r["id"]) for r in remaining} == {k for k, v in verifications.items() if v == "remaining"}


@given(manifest=manifests)
def test_terminal_states_never_change(manifest):
    for terminal in ("COMPLETED", "FAILED"):
        assert d.next_destructive_status(terminal, None, manifest) == terminal
        assert d.next_destructive_status(terminal, {}, manifest) == terminal
