"""Unit tests for LocalJsonRepository (task 3.2; Requirements 3.1, 3.2, 3.5)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from mdr_core.repositories.local_json import JOBS_KEY, LocalJsonRepository

DEP = "deploy-123456789012-us-east-1"


def test_file_format_matches_legacy(state_file: Path, fake_clock) -> None:
    repo = LocalJsonRepository(state_file, clock=fake_clock)
    repo.put_deployment({"deploymentId": DEP, "accountId": "123456789012", "phases": {"p1": "pending"}})
    repo.put_cleanup_job({"inProgress": True, "results": []})
    data = json.loads(state_file.read_text(encoding="utf-8"))
    assert set(data) == {DEP, JOBS_KEY}
    assert data[DEP]["accountId"] == "123456789012"
    assert data[JOBS_KEY]["cleanup"]["jobId"] == "cleanup"


def test_jobs_key_not_a_deployment(state_file: Path, fake_clock) -> None:
    repo = LocalJsonRepository(state_file, clock=fake_clock)
    repo.put_cleanup_job({"inProgress": False})
    assert repo.get_latest_deployment() is None
    assert repo.get_deployment(JOBS_KEY) is None
    repo.update_phase(JOBS_KEY, "p1", "done")
    assert "phases" not in json.loads(state_file.read_text())[JOBS_KEY]


def test_corrupt_file_reads_as_empty(state_file: Path) -> None:
    state_file.write_text("{not json", encoding="utf-8")
    repo = LocalJsonRepository(state_file)
    assert repo.get_latest_deployment() is None
    state_file.write_text("[1, 2]", encoding="utf-8")
    assert repo.get_deployment(DEP) is None
    repo.update_phase(DEP, "p1", "running")
    assert repo.list_phase_statuses(DEP) == {"p1": "running"}


def test_missing_file_and_parent_created(tmp_path: Path) -> None:
    repo = LocalJsonRepository(tmp_path / "nested" / "dir" / "s.json")
    assert repo.get_latest_deployment() is None
    repo.update_phase(DEP, "p2", "done")
    assert (tmp_path / "nested" / "dir" / "s.json").exists()


def test_atomic_write_leaves_no_temp_files(state_file: Path) -> None:
    repo = LocalJsonRepository(state_file)
    for i in range(5):
        repo.update_phase(DEP, "p1", f"s{i}")
    assert [p.name for p in state_file.parent.iterdir()] == [state_file.name]


def test_legacy_records_latest_by_file_order(state_file: Path) -> None:
    legacy = {"deploy-111111111111-us-east-1": {"deploymentId": "deploy-111111111111-us-east-1"},
              "deploy-000000000000-us-west-2": {"deploymentId": "deploy-000000000000-us-west-2"}}
    state_file.write_text(json.dumps(legacy), encoding="utf-8")
    repo = LocalJsonRepository(state_file)
    assert repo.get_latest_deployment()["deploymentId"] == "deploy-000000000000-us-west-2"


def test_records_with_created_at_rank_after_legacy(state_file: Path, fake_clock) -> None:
    state_file.write_text(json.dumps({"deploy-999999999999-us-east-1": {"deploymentId": "deploy-999999999999-us-east-1"}}))
    repo = LocalJsonRepository(state_file, clock=fake_clock)
    repo.update_phase("deploy-000000000001-us-east-1", "p1", "done")
    assert repo.get_latest_deployment()["deploymentId"] == "deploy-000000000001-us-east-1"


def test_created_at_preserved_and_updated_at_changes(state_file: Path, fake_clock) -> None:
    repo = LocalJsonRepository(state_file, clock=fake_clock)
    repo.put_deployment({"deploymentId": DEP})
    first = repo.get_deployment(DEP)
    repo.put_deployment({"deploymentId": DEP, "status": "connected"})
    second = repo.get_deployment(DEP)
    assert second["createdAt"] == first["createdAt"]
    assert second["updatedAt"] > first["updatedAt"]
    assert second["status"] == "connected"


def test_returned_values_are_copies(state_file: Path) -> None:
    repo = LocalJsonRepository(state_file)
    repo.update_phase(DEP, "p1", "done")
    rec = repo.get_deployment(DEP)
    rec["phases"]["p1"] = "tampered"
    assert repo.list_phase_statuses(DEP) == {"p1": "done"}


def test_concurrent_updates_do_not_lose_writes(state_file: Path) -> None:
    repos = [LocalJsonRepository(state_file) for _ in range(4)]  # separate instances share one lock
    phases = ["p1", "p2", "p3", "p4"]

    def work(repo, phase):
        for i in range(25):
            repo.update_phase(DEP, phase, f"s{i}")

    threads = [threading.Thread(target=work, args=(r, p)) for r, p in zip(repos, phases)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert repos[0].list_phase_statuses(DEP) == {p: "s24" for p in phases}


def test_clear_keeps_jobs(state_file: Path) -> None:
    repo = LocalJsonRepository(state_file)
    repo.update_phase(DEP, "p1", "done")
    repo.put_cleanup_job({"done": True})
    repo.clear_deployments()
    assert repo.get_deployment(DEP) is None
    assert repo.get_cleanup_job()["done"] is True
