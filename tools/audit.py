"""Tool audit records (Requirement 8.5).

One record per tool call, written as a single JSON line to logger ``mdr.audit``
(CloudWatch Logs in Lambda). The ``MDR-AgentAudit`` table arrives with Phase 4.
``arguments_hash`` is shared with the Phase 4 approval binding (design §13).
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

from mdr_core.redaction import redact

APPROVAL_FIELDS = frozenset({"approvalId", "confirmApprovalId", "idempotencyKey"})
AUDIT_LOGGER = "mdr.audit"
FIELDS = ("timestamp", "toolName", "risk", "requestId", "sessionId", "actorId", "deploymentId", "approvalId",
          "argumentsHash", "outcome", "errorCode", "durationMs")

logger = logging.getLogger(AUDIT_LOGGER)


def canonical_json(args: Any) -> str:
    cleaned = {k: v for k, v in args.items() if k not in APPROVAL_FIELDS} if isinstance(args, dict) else args
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def arguments_hash(args: Any) -> str:
    return hashlib.sha256(canonical_json(args).encode("utf-8")).hexdigest()


def build_record(*, tool_name: str, risk: str, ctx: Any, identity: Any, args: Any, outcome: str,
                 error_code: str, duration_ms: int) -> dict:
    arg_dict = args if isinstance(args, dict) else {}
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "toolName": tool_name,
        "risk": risk,
        "requestId": getattr(ctx, "requestId", ""),
        "sessionId": getattr(ctx, "sessionId", ""),
        "actorId": getattr(identity, "actor_id", "") if identity else "",
        "deploymentId": arg_dict.get("deploymentId", "") if isinstance(arg_dict.get("deploymentId"), str) else "",
        "approvalId": arg_dict.get("approvalId", "") if isinstance(arg_dict.get("approvalId"), str) else "",
        "argumentsHash": arguments_hash(args),
        "outcome": outcome,
        "errorCode": error_code,
        "durationMs": duration_ms,
    }


def write(record: dict) -> dict:
    safe = redact(record)
    logger.info(json.dumps(safe, ensure_ascii=False, sort_keys=True))
    return safe
