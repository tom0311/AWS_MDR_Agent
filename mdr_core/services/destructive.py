"""Approved destructive cleanup: manifest, estimate, execution, live verification (Phase 5, design §14).

Flow: ``estimate`` (read-only) builds the resource manifest → PRIMARY and CONFIRM approvals bind
its ``argumentsHash`` → ``execute`` deletes exactly the manifest, nothing rediscovered → every
entry is verified live → ``next_destructive_status`` gates ``COMPLETED``.

Manifest entries are ``{"type", "id"}`` sorted by ``(type, id)``. Allowed entries are fixed by
code: the ``CLEANUP_STACKS``, S3 buckets named ``mdr-*`` (the destructive role's IAM scope) and
the official ASR log groups (``SO0111*``).

Job record (Repository cleanup job, ``jobId = "destructive-<idempotencyKey>"``):
``{jobId, kind: "destructive", targetDeploymentId, status, manifest, results, verifications,
attempts, remaining}`` with status ``RUNNING → VERIFYING → COMPLETED`` or ``→ FAILED``.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from ..errors import ValidationError
from .cleanup import ASR_LOG_GROUP_PREFIXES, CLEANUP_STACKS, _delete_stack, _empty_and_delete_bucket, _stack_buckets
from .common import error_code

logger = logging.getLogger("mdr_core.destructive")

STACK, BUCKET, LOG_GROUP = "cloudformation_stack", "s3_bucket", "log_group"
TYPES = (BUCKET, STACK, LOG_GROUP)  # also the execution order: buckets before their stacks
BUCKET_RE = re.compile(r"^mdr-[a-z0-9][a-z0-9.\-]{1,58}$")
MAX_ENTRIES = 50

RUNNING, VERIFYING, COMPLETED, FAILED = "RUNNING", "VERIFYING", "COMPLETED", "FAILED"
DELETED, NOT_FOUND, REMAINING, UNVERIFIED = "deleted", "not_found", "remaining", "unverified"
CONCLUSIVE = frozenset({DELETED, NOT_FOUND, REMAINING})
DEFAULT_MAX_ATTEMPTS = 3
# Stacks deleted through the CloudFormation service role ``CLEANUP_ROLE_ARN`` (see
# infra/stacks/cleanup_role.py). The ASR stack is not covered: if it cannot be deleted with
# the tool role it ends in ``remaining`` with manual steps.
ROLE_STACKS = frozenset({"mdr-foundation", "mdr-routing", "MDR-CrossAccount-Role"})

IMPACT = {
    STACK: "删除 CloudFormation 堆栈及其中全部资源（保留策略为 Retain 的资源除外）。",
    BUCKET: "清空并删除 S3 桶，包括全部对象版本与删除标记；数据不可恢复。",
    LOG_GROUP: "删除 CloudWatch 日志组及其中全部日志；日志不可恢复。",
}
MANUAL_STEPS = {
    STACK: ["在 CloudFormation 控制台打开该堆栈的“事件”页，找到 DELETE_FAILED 的资源与原因。",
            "手动删除或解除依赖被保留的资源（例如非空 S3 桶、被其他堆栈引用的导出值）。",
            "资源处理后重新删除该堆栈，或重新发起清理审批。"],
    BUCKET: ["在 S3 控制台打开该桶，确认没有需要保留的数据。",
             "清空全部对象版本与删除标记（“清空”操作）。",
             "删除该桶。"],
    LOG_GROUP: ["在 CloudWatch Logs 控制台确认该日志组不再需要。",
                "删除该日志组；若提示被订阅或有导出任务，先移除订阅过滤器或等待导出完成。"],
}


# ─── manifest ────────────────────────────────────────────────────────────────

def entry_key(entry: Mapping) -> tuple[str, str]:
    return str(entry.get("type", "")), str(entry.get("id", ""))


def is_allowed(entry: Mapping) -> bool:
    kind, ident = entry_key(entry)
    if kind == STACK:
        return ident in CLEANUP_STACKS
    if kind == BUCKET:
        return bool(BUCKET_RE.fullmatch(ident))
    if kind == LOG_GROUP:
        return ident.startswith(ASR_LOG_GROUP_PREFIXES) and len(ident) <= 512
    return False


def canonical_manifest(entries: Iterable[Mapping]) -> list[dict]:
    """Validated manifest sorted by (type, id). Raises ``ValidationError`` on any bad entry."""
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        if not isinstance(entry, Mapping) or set(entry) != {"type", "id"} or not is_allowed(entry):
            raise ValidationError("资源清单包含不允许删除的资源。", details={"field": "manifest"})
        key = entry_key(entry)
        if key in seen:
            raise ValidationError("资源清单包含重复项。", details={"field": "manifest"})
        seen.add(key)
        out.append({"type": key[0], "id": key[1]})
    if not out or len(out) > MAX_ENTRIES:
        raise ValidationError("资源清单为空或过长。", details={"field": "manifest"})
    return sorted(out, key=entry_key)


def require_canonical(manifest: Any) -> list[dict]:
    """The approved manifest must already be canonical, so its hash has one meaning."""
    if not isinstance(manifest, list):
        raise ValidationError("资源清单格式无效。", details={"field": "manifest"})
    canonical = canonical_manifest(manifest)
    if [entry_key(e) for e in manifest] != [entry_key(e) for e in canonical]:
        raise ValidationError("资源清单必须按 (type, id) 排序。", details={"field": "manifest"})
    return canonical


# ─── estimate (read-only) ────────────────────────────────────────────────────

def _stack_exists(cfn, name: str) -> bool:
    try:
        stacks = cfn.describe_stacks(StackName=name).get("Stacks", [])
    except Exception as exc:  # noqa: BLE001
        if error_code(exc) == "ValidationError":
            return False
        raise
    return bool(stacks) and stacks[0].get("StackStatus") != "DELETE_COMPLETE"


def _asr_log_groups(logs) -> list[str]:
    names: list[str] = []
    for prefix in ASR_LOG_GROUP_PREFIXES:
        for group in logs.describe_log_groups(logGroupNamePrefix=prefix).get("logGroups", []):
            name = group.get("logGroupName", "")
            if name.startswith(prefix) and name not in names:
                names.append(name)
    return names


def estimate(aws, region: str | None, *, empty_buckets: bool) -> dict:
    """Manifest of what a cleanup would delete now, with the impact of each entry."""
    cfn = aws.client("cloudformation", region=region, target_account=True)
    entries: list[dict] = []
    excluded: list[dict] = []
    for stack in CLEANUP_STACKS:
        if not _stack_exists(cfn, stack):
            continue
        entries.append({"type": STACK, "id": stack})
        if empty_buckets:
            for bucket in _stack_buckets(cfn, stack):
                (entries if BUCKET_RE.fullmatch(bucket) else excluded).append({"type": BUCKET, "id": bucket})
    logs = aws.client("logs", region=region, target_account=True)
    entries += [{"type": LOG_GROUP, "id": name} for name in _asr_log_groups(logs)][:MAX_ENTRIES]
    manifest = sorted({entry_key(e): e for e in entries}.values(), key=entry_key)
    return {
        "manifest": manifest,
        "impacts": [{**e, "impact": IMPACT[e["type"]]} for e in manifest],
        "excluded": [{**e, "reason": "名称不在可删除范围（mdr-*）内，需要人工处理。"} for e in excluded],
        "emptyBuckets": empty_buckets,
        "warning": None if empty_buckets or not any(e["type"] == STACK for e in manifest)
        else "未包含 S3 桶：堆栈中的非空桶会导致堆栈删除失败，结果会出现在 remaining 中。",
    }


# ─── status gate (pure) ──────────────────────────────────────────────────────

def next_destructive_status(current: str, verifications: Mapping[tuple[str, str], str] | None,
                            manifest: Iterable[Mapping], *, attempts: int = 0,
                            max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> str:
    """RUNNING → VERIFYING → COMPLETED | FAILED.

    ``verifications`` is None while delete actions are still running. ``COMPLETED`` only when
    every manifest entry, and nothing else, has a conclusive result and none is ``unverified``.
    After ``max_attempts`` verification rounds without that, the job is ``FAILED``.
    """
    if current in (COMPLETED, FAILED):
        return current
    if verifications is None:
        return RUNNING if current == RUNNING else FAILED
    keys = {entry_key(e) for e in manifest}
    if keys and set(verifications) == keys and all(v in CONCLUSIVE for v in verifications.values()):
        return COMPLETED
    return FAILED if attempts >= max_attempts else VERIFYING


def remaining_entries(manifest: Iterable[Mapping], verifications: Mapping[tuple[str, str], str],
                      reasons: Mapping[tuple[str, str], str] | None = None) -> list[dict]:
    """``remaining`` (and, after FAILED, ``unverified``) resources with fixed manual steps."""
    out = []
    for entry in manifest:
        key = entry_key(entry)
        result = verifications.get(key, UNVERIFIED)
        if result in (REMAINING, UNVERIFIED):
            out.append({"type": key[0], "id": key[1],
                        "reason": (reasons or {}).get(key) or ("资源仍然存在" if result == REMAINING else "无法确认是否已删除"),
                        "manualSteps": list(MANUAL_STEPS[key[0]])})
    return out


# ─── execution and live verification ─────────────────────────────────────────

def _exists(aws, region, entry: Mapping) -> bool:
    """True/False from a live query; raises when the query itself fails."""
    kind, ident = entry_key(entry)
    if kind == STACK:
        return _stack_exists(aws.client("cloudformation", region=region, target_account=True), ident)
    if kind == BUCKET:
        try:
            aws.client("s3", region=region, target_account=True).head_bucket(Bucket=ident)
            return True
        except Exception as exc:  # noqa: BLE001
            if error_code(exc) in ("404", "NoSuchBucket", "NotFound"):
                return False
            raise
    groups = aws.client("logs", region=region, target_account=True).describe_log_groups(
        logGroupNamePrefix=ident).get("logGroups", [])
    return any(g.get("logGroupName") == ident for g in groups)


def verify_all(aws, region, manifest: list[dict], existed: Mapping[tuple[str, str], bool],
               previous: Mapping[tuple[str, str], str] | None = None) -> dict[tuple[str, str], str]:
    """Live conclusion per entry; only ``unverified`` ones from ``previous`` are queried again."""
    out: dict[tuple[str, str], str] = dict(previous or {})
    for entry in manifest:
        key = entry_key(entry)
        if out.get(key) in CONCLUSIVE:
            continue
        try:
            present = _exists(aws, region, entry)
        except Exception as exc:  # noqa: BLE001 - the query failed: no conclusion yet
            logger.warning("verify %s failed: %s", key, error_code(exc) or type(exc).__name__)
            out[key] = UNVERIFIED
            continue
        out[key] = REMAINING if present else (DELETED if existed.get(key, True) else NOT_FOUND)
    return out


def _delete(rt, region, entry: Mapping) -> dict:
    kind, ident = entry_key(entry)
    try:
        if kind == STACK:
            role = os.environ.get("CLEANUP_ROLE_ARN", "").strip() if ident in ROLE_STACKS else ""
            result = _delete_stack(rt.aws.client("cloudformation", region=region, target_account=True), ident,
                                   role or None)
            return {"type": kind, "id": ident, "status": result["status"], **({"errorCode": result["errorCode"]}
                                                                              if "errorCode" in result else {})}
        if kind == BUCKET:
            _empty_and_delete_bucket(rt, ident, region)
        else:
            rt.aws.client("logs", region=region, target_account=True).delete_log_group(logGroupName=ident)
        return {"type": kind, "id": ident, "status": "deleted"}
    except Exception as exc:  # noqa: BLE001 - recorded; verification decides the outcome
        code = error_code(exc) or type(exc).__name__
        if code in ("NoSuchBucket", "ResourceNotFoundException"):
            return {"type": kind, "id": ident, "status": "not_found"}
        logger.warning("delete %s %s failed: %s", kind, ident, code)
        return {"type": kind, "id": ident, "status": "error", "errorCode": code}


def _order(manifest: list[dict]) -> list[dict]:
    stack_rank = {name: i for i, name in enumerate(CLEANUP_STACKS)}
    return sorted(manifest, key=lambda e: (TYPES.index(e["type"]), stack_rank.get(e["id"], 0), e["id"]))


def _serialize(verifications: Mapping[tuple[str, str], str]) -> list[dict]:
    return [{"type": k[0], "id": k[1], "result": v} for k, v in sorted(verifications.items())]


def execute(rt, region: str | None, deployment_id: str, manifest: list[dict], job_id: str, *,
            max_attempts: int = DEFAULT_MAX_ATTEMPTS, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Delete exactly ``manifest``, then verify every entry live; returns the final job record."""
    existing = rt.repo.get_cleanup_job(job_id)
    if existing and existing.get("status") in (COMPLETED, FAILED):
        return existing  # same idempotency key: report, do not run twice
    job: dict[str, Any] = {"jobId": job_id, "kind": "destructive", "targetDeploymentId": deployment_id,
                           "status": RUNNING, "manifest": manifest, "results": [], "verifications": [],
                           "attempts": 0, "remaining": []}
    rt.repo.put_cleanup_job(job)

    existed: dict[tuple[str, str], bool] = {}
    for entry in manifest:
        try:
            existed[entry_key(entry)] = _exists(rt.aws, region, entry)
        except Exception:  # noqa: BLE001 - unknown: a later absence counts as "deleted"
            existed[entry_key(entry)] = True
    for entry in _order(manifest):
        job["results"].append(_delete(rt, region, entry))
        rt.repo.put_cleanup_job(job)

    status = next_destructive_status(RUNNING, {}, manifest)  # actions returned → VERIFYING
    verifications: dict[tuple[str, str], str] = {}
    reasons = {entry_key(r): f"删除失败：{r['errorCode']}" for r in job["results"] if r.get("errorCode")}
    attempts = 0
    while status == VERIFYING:
        if attempts:
            sleep(min(2 ** attempts, 30))  # backoff before re-querying unverified entries
        verifications = verify_all(rt.aws, region, manifest, existed, verifications)
        attempts += 1
        status = next_destructive_status(VERIFYING, verifications, manifest, attempts=attempts,
                                         max_attempts=max_attempts)
        job.update({"status": status, "attempts": attempts, "verifications": _serialize(verifications)})
        rt.repo.put_cleanup_job(job)
    job["remaining"] = remaining_entries(manifest, verifications, reasons)
    rt.repo.put_cleanup_job(job)
    return job
