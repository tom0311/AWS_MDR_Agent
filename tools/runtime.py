"""Tool execution pipeline (Requirements 8.2–8.5, 13.1, 13.4).

``invoke_tool`` is the only way a tool runs:

    lookup -> identity -> Schema -> semantic allowlists -> approval (CHANGE/DESTRUCTIVE)
           -> handler -> finalize_tool_result -> exactly one audit record -> result

Every failure, at any step, becomes an Error_Envelope inside ``{"ok": false}`` and is
still audited once. Handlers never return to the caller directly.
"""

from __future__ import annotations

import time
from typing import Any

from mdr_core.errors import NotFoundError, to_error_envelope
from mdr_core.redaction import finalize_tool_result

from . import audit
from .approvals import ApprovalVerifier
from .catalog import CATALOG
from .identity import IdentityResolver
from .settings import ToolSettings
from .validation import validate


def invoke_tool(name: str, args: Any, *, ctx, rt, settings: ToolSettings, identity_resolver: IdentityResolver,
                approvals: ApprovalVerifier, headers: dict | None = None, target: str | None = None) -> dict:
    started = time.monotonic()
    spec = CATALOG.get(name)
    identity = None
    outcome, error_code = "error", ""
    try:
        if spec is None or (target is not None and spec.target != target):
            raise NotFoundError("工具不存在。")
        identity = identity_resolver.resolve(headers or {})
        valid = validate(spec, args, settings)
        if spec.requires_approval_stages:
            approvals.verify(tool_name=name, args=valid, stages=spec.requires_approval_stages, ctx=ctx,
                             identity=identity)
        result = finalize_tool_result(spec.handler(valid, rt, ctx))
        outcome = "success"
        return {"ok": True, "result": result}
    except Exception as exc:  # noqa: BLE001 - every failure becomes an Error_Envelope
        status, envelope = to_error_envelope(exc, getattr(ctx, "requestId", None))
        error_code = envelope["code"]
        outcome = "denied" if error_code in ("UNAUTHENTICATED", "UNAUTHORIZED") else "error"
        return {"ok": False, "status": status, "error": finalize_tool_result(envelope)}
    finally:
        audit.write(audit.build_record(
            tool_name=name if isinstance(name, str) else "", risk=spec.risk if spec else "", ctx=ctx,
            identity=identity, args=args, outcome=outcome, error_code=error_code,
            duration_ms=int((time.monotonic() - started) * 1000)))
