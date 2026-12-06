"""Property 1: Repository 写读往返 (task 3.5).

Validates: Requirements 3.1, 3.5
"""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from tests.contract.repo_fixtures import dynamodb_repo, local_repo

from .repo_strategies import cleanup_jobs, deployment_ids, deployment_records, phases, statuses


@pytest.mark.parametrize("factory", [local_repo, dynamodb_repo], ids=["local", "dynamodb"])
@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(records=st.lists(deployment_records, min_size=1, max_size=4, unique_by=lambda r: r["deploymentId"]),
       job=cleanup_jobs)
def test_put_get_roundtrip(factory, records, job) -> None:
    with factory() as repo:
        created = {}
        for rec in records:
            repo.put_deployment(rec)
            created[rec["deploymentId"]] = repo.get_deployment(rec["deploymentId"])["createdAt"]
        for rec in records:
            repo.put_deployment(rec)  # second write keeps createdAt
        for rec in records:
            got = repo.get_deployment(rec["deploymentId"])
            assert {k: v for k, v in got.items() if k not in ("createdAt", "updatedAt")} == \
                {k: v for k, v in rec.items() if k != "createdAt"}
            assert got["createdAt"] == created[rec["deploymentId"]]
        repo.put_cleanup_job(job)
        assert repo.get_cleanup_job(job.get("jobId", "cleanup")) == {**job, "jobId": job.get("jobId", "cleanup")}


@pytest.mark.parametrize("factory", [local_repo, dynamodb_repo], ids=["local", "dynamodb"])
@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(records=st.lists(deployment_records, min_size=1, max_size=3, unique_by=lambda r: r["deploymentId"]),
       target=st.integers(min_value=0, max_value=2), phase=phases, status=statuses)
def test_update_phase_isolated(factory, records, target, phase, status) -> None:
    with factory() as repo:
        for rec in records:
            repo.put_deployment(rec)
        before = {r["deploymentId"]: repo.get_deployment(r["deploymentId"]) for r in records}
        dep_id = records[target % len(records)]["deploymentId"]
        repo.update_phase(dep_id, phase, status)

        statuses_after = repo.list_phase_statuses(dep_id)
        assert statuses_after[phase] == status
        old_phases = before[dep_id].get("phases", {})
        assert {k: v for k, v in statuses_after.items() if k != phase} == \
            {k: v for k, v in old_phases.items() if k != phase}
        for other, rec in before.items():
            if other != dep_id:
                assert repo.get_deployment(other) == rec


@settings(max_examples=50, deadline=None)
@given(dep_id=deployment_ids, phase=phases, status=statuses)
def test_update_phase_on_missing_record_creates_it(dep_id, phase, status) -> None:
    with local_repo() as repo:
        repo.update_phase(dep_id, phase, status)
        assert repo.list_phase_statuses(dep_id) == {phase: status}
