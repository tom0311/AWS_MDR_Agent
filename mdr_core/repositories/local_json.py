"""Local JSON file Repository (Requirements 3.1, 3.2, 3.5).

File format is compatible with the legacy ``local_store.py``:

    {"<deploymentId>": {...record...}, ..., "_jobs": {"cleanup": {...job...}}}

- Top-level keys starting with ``_`` are reserved and never treated as deployments.
- Writes go to a temporary file and are moved into place with ``os.replace``.
- A corrupt or non-object file reads as empty state (legacy behaviour).
- One lock per resolved file path is shared by all instances in the process, so the
  legacy ``local_store`` wrapper and the services cannot interleave writes.
- Legacy records without ``createdAt``: when no record has ``createdAt``,
  ``get_latest_deployment`` returns the last record in file order (legacy
  ``get_latest``); records that have ``createdAt`` always rank after those that do not.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from .base import (
    DEFAULT_JOB_ID,
    CleanupJob,
    Clock,
    DeploymentRecord,
    Repository,
    SystemClock,
    clone,
    is_reserved,
)

JOBS_KEY = "_jobs"

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _locks_guard:
        return _locks.setdefault(key, threading.RLock())


class LocalJsonRepository(Repository):
    def __init__(self, path: str | os.PathLike, clock: Clock | None = None) -> None:
        self.path = Path(path)
        self._clock = clock or SystemClock()
        self._lock = _lock_for(self.path)

    # ─── file I/O ───────────────────────────────────────────────────────
    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".mdr-state-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, default=str, ensure_ascii=False)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise

    @staticmethod
    def _deployments(data: dict) -> list[tuple[str, dict]]:
        return [(k, v) for k, v in data.items() if not is_reserved(k) and isinstance(v, dict)]

    # ─── Repository ─────────────────────────────────────────────────────
    def create_deployment(self, record: DeploymentRecord) -> DeploymentRecord | None:
        dep_id = record.get("deploymentId", "")
        if not dep_id:
            return None
        with self._lock:
            data = self._load()
            existing = data.get(dep_id)
            if isinstance(existing, dict) and not is_reserved(dep_id):
                return clone(existing)
            now = self._clock.now_iso()
            stored = clone(dict(record))
            stored.setdefault("createdAt", now)
            stored["updatedAt"] = now
            data[dep_id] = stored
            self._save(data)
            return clone(stored)

    def put_deployment(self, record: DeploymentRecord) -> None:
        dep_id = record.get("deploymentId", "")
        if not dep_id or is_reserved(dep_id):
            return
        with self._lock:
            data = self._load()
            existing = data.get(dep_id) if isinstance(data.get(dep_id), dict) else {}
            now = self._clock.now_iso()
            stored = clone(dict(record))
            stored["createdAt"] = existing.get("createdAt") or stored.get("createdAt") or now
            stored["updatedAt"] = now
            data[dep_id] = stored
            self._save(data)

    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None:
        if not deployment_id or is_reserved(deployment_id):
            return None
        with self._lock:
            item = self._load().get(deployment_id)
        return clone(item) if isinstance(item, dict) else None

    def get_latest_deployment(self) -> DeploymentRecord | None:
        with self._lock:
            records = self._deployments(self._load())
        if not records:
            return None
        # Rank: (has createdAt, createdAt, legacy file order or deploymentId)
        def rank(item: tuple[int, tuple[str, dict]]):
            index, (key, rec) = item
            created = rec.get("createdAt")
            if created:
                return (1, str(created), str(rec.get("deploymentId", key)), 0)
            return (0, "", "", index)

        _, (_, best) = max(enumerate(records), key=rank)
        return clone(best)

    def update_phase(self, deployment_id: str, phase: str, status: str) -> None:
        if not deployment_id or is_reserved(deployment_id):
            return
        with self._lock:
            data = self._load()
            now = self._clock.now_iso()
            item = data.get(deployment_id)
            if not isinstance(item, dict):
                item = {"deploymentId": deployment_id, "createdAt": now}
            phases = item.get("phases") if isinstance(item.get("phases"), dict) else {}
            phases[phase] = status
            item["phases"] = phases
            item["deploymentId"] = deployment_id
            item["updatedAt"] = now
            data[deployment_id] = item
            self._save(data)

    def update_status(self, deployment_id: str, status: str) -> None:
        if not deployment_id or is_reserved(deployment_id):
            return
        with self._lock:
            data = self._load()
            item = data.get(deployment_id)
            if not isinstance(item, dict):
                return
            item["status"] = status
            item["updatedAt"] = self._clock.now_iso()
            self._save(data)

    def list_phase_statuses(self, deployment_id: str) -> dict[str, str]:
        item = self.get_deployment(deployment_id)
        phases = (item or {}).get("phases")
        return dict(phases) if isinstance(phases, dict) else {}

    def get_cleanup_job(self, job_id: str = DEFAULT_JOB_ID) -> CleanupJob | None:
        with self._lock:
            jobs = self._load().get(JOBS_KEY)
        job = jobs.get(job_id) if isinstance(jobs, dict) else None
        return clone(job) if isinstance(job, dict) else None

    def put_cleanup_job(self, job: CleanupJob) -> None:
        job_id = job.get("jobId") or DEFAULT_JOB_ID
        with self._lock:
            data = self._load()
            jobs = data.get(JOBS_KEY) if isinstance(data.get(JOBS_KEY), dict) else {}
            stored = clone(dict(job))
            stored["jobId"] = job_id
            jobs[job_id] = stored
            data[JOBS_KEY] = jobs
            self._save(data)

    def clear_deployments(self) -> None:
        with self._lock:
            data = self._load()
            kept = {k: v for k, v in data.items() if is_reserved(k)}
            self._save(kept)
