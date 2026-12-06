"""DynamoDB Repository (Requirements 3.1, 3.3, 3.5, 3.8).

Table ``STATE_TABLE_NAME`` (partition key ``deploymentId``). Cleanup jobs are stored
under ``deploymentId = "_job#<jobId>"`` with ``recordType = "CLEANUP_JOB"``; deployment
queries skip keys starting with ``_``.

Failure handling (Requirement 3.8): a missing table name, a missing table, or any AWS
error other than an expected ``ConditionalCheckFailedException`` raises
``RepositoryUnavailableError`` with the original error as ``__cause__``. There is no
retry against a local file and no in-memory cache.

The table resource is created lazily on first access, so constructing the repository
never calls AWS (a Lambda whose routes never touch state, e.g. Compliance, still works
without table permissions).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ..errors import RepositoryUnavailableError
from .base import (
    DEFAULT_JOB_ID,
    CleanupJob,
    Clock,
    DeploymentRecord,
    Repository,
    SystemClock,
    clone,
    is_reserved,
    latest_of,
)

JOB_PREFIX = "_job#"
JOB_RECORD_TYPE = "CLEANUP_JOB"
_UNAVAILABLE = "部署状态存储不可用，请稍后重试或联系管理员。"


def _to_dynamo(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_dynamo(v) for v in value]
    return value


def _from_dynamo(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamo(v) for v in value]
    return value


def _is_conditional_failure(exc: BaseException) -> bool:
    response = getattr(exc, "response", None) or {}
    return (response.get("Error") or {}).get("Code") == "ConditionalCheckFailedException"


class DynamoDBRepository(Repository):
    def __init__(self, table_name: str, aws: Any, clock: Clock | None = None, region: str | None = None) -> None:
        if not table_name:
            raise RepositoryUnavailableError("缺少 STATE_TABLE_NAME 配置。")
        self.table_name = table_name
        self._aws = aws
        self._region = region
        self._clock = clock or SystemClock()
        self._table = None

    # ─── access helpers ─────────────────────────────────────────────────
    @property
    def table(self):
        if self._table is None:
            try:
                self._table = self._aws.resource("dynamodb", region=self._region, target_account=False).Table(
                    self.table_name)
            except Exception as exc:  # noqa: BLE001 - every failure means the store is unavailable
                raise RepositoryUnavailableError(_UNAVAILABLE) from exc
        return self._table

    def _call(self, fn, *args, allow_conditional: bool = False, **kwargs):
        """Run a table call, converting AWS failures to RepositoryUnavailableError.

        Returns ``None`` on ConditionalCheckFailedException when ``allow_conditional``.
        """
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return fn(*args, **kwargs)
        except ClientError as exc:
            if allow_conditional and _is_conditional_failure(exc):
                return None
            raise RepositoryUnavailableError(_UNAVAILABLE) from exc
        except BotoCoreError as exc:
            raise RepositoryUnavailableError(_UNAVAILABLE) from exc

    def _get(self, key: str) -> dict | None:
        resp = self._call(self.table.get_item, Key={"deploymentId": key}, ConsistentRead=True)
        item = (resp or {}).get("Item")
        return _from_dynamo(item) if item else None

    def _scan_all(self) -> list[dict]:
        items: list[dict] = []
        kwargs: dict = {"ConsistentRead": True}
        while True:
            resp = self._call(self.table.scan, **kwargs)
            items.extend(_from_dynamo(i) for i in resp.get("Items", []))
            last = resp.get("LastEvaluatedKey")
            if not last:
                return items
            kwargs["ExclusiveStartKey"] = last

    # ─── Repository ─────────────────────────────────────────────────────
    def create_deployment(self, record: DeploymentRecord) -> DeploymentRecord | None:
        dep_id = record.get("deploymentId", "")
        if not dep_id:
            return None
        if is_reserved(dep_id):
            return None
        now = self._clock.now_iso()
        stored = clone(dict(record))
        stored.setdefault("createdAt", now)
        stored["updatedAt"] = now
        resp = self._call(
            self.table.put_item,
            Item=_to_dynamo(stored),
            ConditionExpression="attribute_not_exists(deploymentId)",
            allow_conditional=True,
        )
        if resp is None:  # already exists
            return self._get(dep_id)
        return stored

    def put_deployment(self, record: DeploymentRecord) -> None:
        dep_id = record.get("deploymentId", "")
        if not dep_id or is_reserved(dep_id):
            return
        existing = self._get(dep_id) or {}
        now = self._clock.now_iso()
        stored = clone(dict(record))
        stored["createdAt"] = existing.get("createdAt") or stored.get("createdAt") or now
        stored["updatedAt"] = now
        self._call(self.table.put_item, Item=_to_dynamo(stored))

    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None:
        if not deployment_id or is_reserved(deployment_id):
            return None
        return self._get(deployment_id)

    def get_latest_deployment(self) -> DeploymentRecord | None:
        records = [i for i in self._scan_all() if not is_reserved(str(i.get("deploymentId", "")))]
        best = latest_of(records)
        return clone(best) if best else None

    def update_phase(self, deployment_id: str, phase: str, status: str) -> None:
        if not deployment_id or is_reserved(deployment_id):
            return
        for _ in range(3):
            now = self._clock.now_iso()
            # 1. phases map exists: set one entry.
            done = self._call(
                self.table.update_item,
                Key={"deploymentId": deployment_id},
                UpdateExpression="SET phases.#p = :s, updatedAt = :now",
                ConditionExpression="attribute_exists(phases)",
                ExpressionAttributeNames={"#p": phase},
                ExpressionAttributeValues={":s": status, ":now": now},
                allow_conditional=True,
            )
            if done is not None:
                return
            # 2. record or phases missing: create the map (and the record if needed).
            done = self._call(
                self.table.update_item,
                Key={"deploymentId": deployment_id},
                UpdateExpression="SET phases = :m, createdAt = if_not_exists(createdAt, :now), updatedAt = :now",
                ConditionExpression="attribute_not_exists(phases)",
                ExpressionAttributeValues={":m": {phase: status}, ":now": now},
                allow_conditional=True,
            )
            if done is not None:
                return
        raise RepositoryUnavailableError(_UNAVAILABLE)

    def update_status(self, deployment_id: str, status: str) -> None:
        if not deployment_id or is_reserved(deployment_id):
            return
        self._call(
            self.table.update_item,
            Key={"deploymentId": deployment_id},
            UpdateExpression="SET #s = :s, updatedAt = :now",
            ConditionExpression="attribute_exists(deploymentId)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": status, ":now": self._clock.now_iso()},
            allow_conditional=True,
        )

    def list_phase_statuses(self, deployment_id: str) -> dict[str, str]:
        item = self.get_deployment(deployment_id)
        phases = (item or {}).get("phases")
        return dict(phases) if isinstance(phases, dict) else {}

    def get_cleanup_job(self, job_id: str = DEFAULT_JOB_ID) -> CleanupJob | None:
        item = self._get(JOB_PREFIX + job_id)
        if not item:
            return None
        item.pop("deploymentId", None)
        item.pop("recordType", None)
        return item

    def put_cleanup_job(self, job: CleanupJob) -> None:
        job_id = job.get("jobId") or DEFAULT_JOB_ID
        stored = clone(dict(job))
        stored["jobId"] = job_id
        item = {**stored, "deploymentId": JOB_PREFIX + job_id, "recordType": JOB_RECORD_TYPE}
        self._call(self.table.put_item, Item=_to_dynamo(item))

    def clear_deployments(self) -> None:
        keys = [i["deploymentId"] for i in self._scan_all() if not is_reserved(str(i.get("deploymentId", "")))]
        if not keys:
            return

        def _batch_delete() -> None:
            with self.table.batch_writer() as batch:
                for key in keys:
                    batch.delete_item(Key={"deploymentId": key})

        self._call(_batch_delete)
