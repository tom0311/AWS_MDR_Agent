"""Repository contract tests shared by both implementations (task 3.4; Requirement 3.6)."""

from __future__ import annotations

import pytest

from .repo_fixtures import dynamodb_repo, local_repo

A = "deploy-111111111111-us-east-1"
B = "deploy-222222222222-us-west-2"


@pytest.fixture(params=["local", "dynamodb"])
def repo(request):
    factory = local_repo if request.param == "local" else dynamodb_repo
    with factory() as r:
        yield r


def _strip_times(rec):
    return {k: v for k, v in (rec or {}).items() if k not in ("createdAt", "updatedAt")}


def test_create_then_get(repo) -> None:
    rec = repo.create_deployment({"deploymentId": A, "accountId": "111111111111", "region": "us-east-1",
                                  "externalId": "x", "status": "authorizing", "phases": {"p1": "pending"}})
    assert rec["createdAt"] and rec["updatedAt"]
    assert repo.get_deployment(A) == rec


def test_create_existing_returns_existing(repo) -> None:
    first = repo.create_deployment({"deploymentId": A, "externalId": "first"})
    second = repo.create_deployment({"deploymentId": A, "externalId": "second"})
    assert second == first


def test_put_upserts_and_preserves_created_at(repo) -> None:
    repo.put_deployment({"deploymentId": A, "status": "authorizing"})
    created = repo.get_deployment(A)["createdAt"]
    repo.put_deployment({"deploymentId": A, "status": "connected", "phases": {"p1": "done"}})
    rec = repo.get_deployment(A)
    assert _strip_times(rec) == {"deploymentId": A, "status": "connected", "phases": {"p1": "done"}}
    assert rec["createdAt"] == created


def test_get_missing_and_empty_id(repo) -> None:
    assert repo.get_deployment(A) is None
    assert repo.get_deployment("") is None
    assert repo.list_phase_statuses(A) == {}
    assert repo.get_latest_deployment() is None


def test_get_latest_by_created_at(repo) -> None:
    repo.update_phase(B, "p1", "done")
    repo.update_phase(A, "p1", "done")
    assert repo.get_latest_deployment()["deploymentId"] == A


def test_update_phase_creates_and_updates(repo) -> None:
    repo.update_phase(A, "p1", "running")
    assert repo.list_phase_statuses(A) == {"p1": "running"}
    repo.update_phase(A, "p1", "done")
    repo.update_phase(A, "p2", "failed")
    assert repo.list_phase_statuses(A) == {"p1": "done", "p2": "failed"}
    assert repo.get_deployment(A)["deploymentId"] == A


def test_update_phase_leaves_other_records(repo) -> None:
    repo.update_phase(A, "p1", "done")
    repo.update_phase(B, "p1", "running")
    assert repo.list_phase_statuses(A) == {"p1": "done"}


def test_update_status_existing_and_missing(repo) -> None:
    repo.update_status(A, "connected")
    assert repo.get_deployment(A) is None
    repo.put_deployment({"deploymentId": A, "status": "authorizing"})
    repo.update_status(A, "connected")
    assert repo.get_deployment(A)["status"] == "connected"


def test_empty_id_writes_are_noops(repo) -> None:
    repo.update_phase("", "p1", "done")
    repo.update_status("", "connected")
    repo.put_deployment({"deploymentId": ""})
    assert repo.create_deployment({"deploymentId": ""}) is None
    assert repo.get_latest_deployment() is None


def test_cleanup_job_roundtrip(repo) -> None:
    assert repo.get_cleanup_job() is None
    job = {"inProgress": True, "done": False, "startTime": 1700000000.5,
           "results": [{"stack": "mdr-asr-orchestrator", "status": "deleting"}]}
    repo.put_cleanup_job(job)
    assert repo.get_cleanup_job() == {**job, "jobId": "cleanup"}
    repo.put_cleanup_job({"jobId": "other", "done": True})
    assert repo.get_cleanup_job("other") == {"jobId": "other", "done": True}
    assert repo.get_latest_deployment() is None


def test_clear_deployments_keeps_jobs(repo) -> None:
    repo.update_phase(A, "p1", "done")
    repo.update_phase(B, "p1", "done")
    repo.put_cleanup_job({"done": True})
    repo.clear_deployments()
    assert repo.get_deployment(A) is None and repo.get_deployment(B) is None
    assert repo.get_latest_deployment() is None
    assert repo.get_cleanup_job()["done"] is True


def test_returned_records_are_copies(repo) -> None:
    repo.update_phase(A, "p1", "done")
    rec = repo.get_deployment(A)
    rec["phases"]["p1"] = "tampered"
    assert repo.list_phase_statuses(A) == {"p1": "done"}
