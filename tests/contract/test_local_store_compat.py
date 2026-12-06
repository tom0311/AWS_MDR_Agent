"""local_store compatibility (task 3.7; Requirement 3.2).

The frozen legacy implementation (tests/fixtures/legacy_local_store.py) and the new
LocalJsonRepository must agree on the same file.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import local_store
from mdr_core.repositories.local_json import LocalJsonRepository
from tests.fixtures import legacy_local_store as legacy

A = "deploy-111111111111-us-east-1"
B = "deploy-222222222222-us-west-2"


def _strip(rec):
    return {k: v for k, v in (rec or {}).items() if k not in ("createdAt", "updatedAt")}


def test_new_repo_reads_legacy_file(state_file: Path) -> None:
    legacy.put_item({"deploymentId": A, "accountId": "111111111111", "status": "authorizing",
                     "phases": {"p1": "pending"}})
    legacy.update_phase(A, "p1", "done")
    legacy.update_phase(B, "p2", "running")
    legacy.update_status(A, "connected")

    repo = LocalJsonRepository(state_file)
    assert repo.get_deployment(A) == legacy.get_item(A)
    assert repo.get_deployment(B) == legacy.get_item(B)
    assert repo.get_latest_deployment() == legacy.get_latest()


def test_legacy_reads_file_written_by_new_repo(state_file: Path) -> None:
    repo = LocalJsonRepository(state_file)
    repo.put_deployment({"deploymentId": A, "status": "authorizing", "phases": {"p1": "pending"}})
    repo.update_phase(A, "p1", "done")
    assert _strip(legacy.get_item(A)) == {"deploymentId": A, "status": "authorizing", "phases": {"p1": "done"}}
    # Cleanup jobs live under a reserved key the legacy code treats as an ordinary entry.
    repo.put_cleanup_job({"done": True})
    assert json.loads(state_file.read_text())["_jobs"]["cleanup"]["done"] is True


def test_wrapper_keeps_signatures_and_behaviour(state_file: Path) -> None:
    importlib.reload(local_store)
    local_store.put_item({"deploymentId": A, "status": "authorizing"})
    local_store.update_phase(A, "p1", "running")
    local_store.update_status(A, "connected")
    local_store.update_status(B, "connected")  # missing: no-op
    local_store.put_item({"noId": True})  # no id: no-op
    assert _strip(local_store.get_item(A)) == {"deploymentId": A, "status": "connected", "phases": {"p1": "running"}}
    assert local_store.get_item(B) is None
    assert local_store.get_latest()["deploymentId"] == A
    local_store.clear()
    assert local_store.get_latest() is None and local_store.get_item(A) is None


def test_wrapper_and_legacy_share_file(state_file: Path) -> None:
    legacy.update_phase(A, "p3", "done")
    assert local_store.get_item(A)["phases"] == {"p3": "done"}
    local_store.update_phase(A, "p4", "running")
    assert legacy.get_item(A)["phases"] == {"p3": "done", "p4": "running"}


def test_wrapper_is_marked_deprecated() -> None:
    assert "DEPRECATED" in (local_store.__doc__ or "")
