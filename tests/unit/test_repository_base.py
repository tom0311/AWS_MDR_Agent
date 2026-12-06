"""Unit tests for mdr_core.repositories.base (task 3.1; Requirements 3.1, 3.5)."""

from __future__ import annotations

import pytest

from mdr_core.repositories.base import Repository, SystemClock, is_reserved, latest_of

EXPECTED = {
    "create_deployment", "put_deployment", "get_deployment", "get_latest_deployment", "update_phase",
    "update_status", "list_phase_statuses", "get_cleanup_job", "put_cleanup_job", "clear_deployments",
}


def test_abstract_methods() -> None:
    assert Repository.__abstractmethods__ == EXPECTED
    with pytest.raises(TypeError):
        Repository()  # type: ignore[abstract]


def test_contract_documented() -> None:
    import mdr_core.repositories.base as base

    doc = base.__doc__ or ""
    for phrase in ("update_phase", "update_status", "get_latest_deployment", "``_``", "empty ``deploymentId``"):
        assert phrase in doc


def test_latest_of_ordering() -> None:
    recs = [
        {"deploymentId": "deploy-b", "createdAt": "2026-01-01T00:00:01+00:00"},
        {"deploymentId": "deploy-a", "createdAt": "2026-01-01T00:00:02+00:00"},
        {"deploymentId": "deploy-c", "createdAt": "2026-01-01T00:00:02+00:00"},
    ]
    assert latest_of(recs)["deploymentId"] == "deploy-c"
    assert latest_of([]) is None


def test_reserved_and_clock() -> None:
    assert is_reserved("_jobs") and not is_reserved("deploy-123")
    assert SystemClock().now_iso().endswith("+00:00")
