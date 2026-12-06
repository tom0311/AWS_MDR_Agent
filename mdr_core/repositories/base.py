"""Repository interface and data models (Requirements 3.1, 3.5).

Both implementations (``LocalJsonRepository`` and ``DynamoDBRepository``) must satisfy
the same contract, verified by ``tests/contract/test_repository_contract.py``:

- An empty ``deploymentId`` is a no-op for every write and returns ``None`` / ``{}``
  for reads.
- ``create_deployment``: stores the record if no record with that id exists and
  returns it; if one exists, returns the existing record unchanged.
- ``put_deployment``: upsert. ``createdAt`` of an existing record is preserved;
  ``updatedAt`` is set to now.
- ``update_phase``: creates ``{deploymentId, phases: {phase: status}}`` when the
  record does not exist (same as legacy ``local_store.update_phase``).
- ``update_status``: does nothing when the record does not exist (same as legacy
  ``local_store.update_status``).
- ``get_latest_deployment``: the record with the greatest ``createdAt``; ties broken
  by the greatest ``deploymentId``.
- Keys starting with ``_`` are reserved (cleanup jobs) and are never returned by
  deployment queries.
- ``clear_deployments`` removes deployment records only; cleanup jobs are kept.
- Returned dicts are copies; mutating them does not change stored state.
"""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Protocol, TypedDict

PHASES = ("p1", "p2", "p3", "p4", "p5")
PHASE_STATUSES = ("pending", "running", "done", "failed")
RESERVED_PREFIX = "_"
DEFAULT_JOB_ID = "cleanup"


class DeploymentRecord(TypedDict, total=False):
    deploymentId: str
    accountId: str
    region: str
    externalId: str
    status: str
    phases: dict[str, str]
    createdAt: str
    updatedAt: str


class CleanupJob(TypedDict, total=False):
    jobId: str
    inProgress: bool
    done: bool
    startTime: float | None
    results: list[dict]


class Clock(Protocol):
    def now_iso(self) -> str: ...


class SystemClock:
    def now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()


def is_reserved(key: str) -> bool:
    return key.startswith(RESERVED_PREFIX)


def latest_of(records: list[DeploymentRecord]) -> DeploymentRecord | None:
    """Apply the ``get_latest_deployment`` ordering rule."""
    if not records:
        return None
    return max(records, key=lambda r: (str(r.get("createdAt", "")), str(r.get("deploymentId", ""))))


def clone(value):
    return copy.deepcopy(value)


class Repository(ABC):
    """State access used by every service. See the module docstring for the contract."""

    @abstractmethod
    def create_deployment(self, record: DeploymentRecord) -> DeploymentRecord | None: ...

    @abstractmethod
    def put_deployment(self, record: DeploymentRecord) -> None: ...

    @abstractmethod
    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None: ...

    @abstractmethod
    def get_latest_deployment(self) -> DeploymentRecord | None: ...

    @abstractmethod
    def update_phase(self, deployment_id: str, phase: str, status: str) -> None: ...

    @abstractmethod
    def update_status(self, deployment_id: str, status: str) -> None: ...

    @abstractmethod
    def list_phase_statuses(self, deployment_id: str) -> dict[str, str]: ...

    @abstractmethod
    def get_cleanup_job(self, job_id: str = DEFAULT_JOB_ID) -> CleanupJob | None: ...

    @abstractmethod
    def put_cleanup_job(self, job: CleanupJob) -> None: ...

    @abstractmethod
    def clear_deployments(self) -> None: ...
