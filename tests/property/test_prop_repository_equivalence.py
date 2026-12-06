"""Property 2: Local_Repository 与 DynamoDB_Repository 行为等价 (task 3.6).

Validates: Requirements 3.1, 3.3, 3.6
"""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path

from hypothesis import settings
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from moto import mock_aws

from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.repositories.dynamodb import DynamoDBRepository
from mdr_core.repositories.local_json import LocalJsonRepository
from tests.contract.repo_fixtures import create_table

from .repo_strategies import cleanup_jobs, deployment_ids, deployment_records, phases, statuses

_AWS = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing"}


class StepClock:
    """Shared clock advanced once per rule, so timestamps match even when the two
    implementations read the clock a different number of times."""

    def __init__(self) -> None:
        self.t = 1_700_000_000

    def tick(self) -> None:
        self.t += 1

    def now_iso(self) -> str:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(self.t, tz=timezone.utc).isoformat()


class RepositoryEquivalence(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._saved = {k: os.environ.get(k) for k in _AWS}
        os.environ.update(_AWS)
        self._mock = mock_aws()
        self._mock.start()
        table = f"MDR-DeploymentState-{uuid.uuid4().hex[:8]}"
        create_table(table)
        self._tmp = tempfile.TemporaryDirectory()
        self.clock = StepClock()
        self.local = LocalJsonRepository(Path(self._tmp.name) / "s.json", clock=self.clock)
        self.ddb = DynamoDBRepository(table, AwsClientFactory(), clock=self.clock)
        self.known: list[str] = []

    def teardown(self) -> None:
        self._mock.stop()
        self._tmp.cleanup()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _both(self, fn):
        self.clock.tick()
        a, b = fn(self.local), fn(self.ddb)
        assert a == b, (a, b)
        return a

    @rule(rec=deployment_records)
    def create(self, rec):
        self.known.append(rec["deploymentId"])
        self._both(lambda r: r.create_deployment(rec))

    @rule(rec=deployment_records)
    def put(self, rec):
        self.known.append(rec["deploymentId"])
        self._both(lambda r: r.put_deployment(rec))

    @rule(dep_id=deployment_ids)
    def get(self, dep_id):
        self._both(lambda r: r.get_deployment(dep_id))

    @rule()
    def get_known(self):
        for dep_id in self.known[-3:]:
            self._both(lambda r: r.get_deployment(dep_id))

    @rule()
    def latest(self):
        self._both(lambda r: r.get_latest_deployment())

    @rule(dep_id=deployment_ids, phase=phases, status=statuses)
    def update_phase(self, dep_id, phase, status):
        self.known.append(dep_id)
        self._both(lambda r: r.update_phase(dep_id, phase, status))

    @rule(phase=phases, status=statuses)
    def update_phase_known(self, phase, status):
        if self.known:
            self._both(lambda r: r.update_phase(self.known[-1], phase, status))

    @rule(status=statuses)
    def update_status_known(self, status):
        if self.known:
            self._both(lambda r: r.update_status(self.known[0], status))

    @rule(dep_id=deployment_ids)
    def update_status_missing(self, dep_id):
        self._both(lambda r: r.update_status(dep_id, "connected"))

    @rule()
    def list_phases(self):
        for dep_id in self.known[-3:]:
            self._both(lambda r: r.list_phase_statuses(dep_id))

    @rule(job=cleanup_jobs)
    def put_job(self, job):
        self._both(lambda r: r.put_cleanup_job(job))

    @rule()
    def get_job(self):
        self._both(lambda r: r.get_cleanup_job())
        self._both(lambda r: r.get_cleanup_job("retry"))

    @rule()
    def clear(self):
        self._both(lambda r: r.clear_deployments())

    @invariant()
    def latest_matches(self):
        self._both(lambda r: r.get_latest_deployment())


RepositoryEquivalence.TestCase.settings = settings(max_examples=100, stateful_step_count=10, deadline=None)
TestRepositoryEquivalence = RepositoryEquivalence.TestCase
