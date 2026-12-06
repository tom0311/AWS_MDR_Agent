"""Span attributes for OTEL traces (Req 10.8, 13.1, 13.4). Span objects are duck-typed."""

from __future__ import annotations

from typing import Any

from opentelemetry import trace

from mdr_core.context import RequestContext
from mdr_core.redaction import redact

CONTEXT_KEYS = ("requestId", "sessionId", "actorId", "deploymentId", "approvalId", "executionArn")
_FORBIDDEN = ("authorization", "token", "jwt")


def _forbidden(key: str) -> bool:
    k = key.lower()
    return any(f in k for f in _FORBIDDEN)


def span_attributes(ctx: RequestContext, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    attrs: dict[str, Any] = {f"mdr.{k}": getattr(ctx, k) for k in CONTEXT_KEYS}
    for key, value in (extra or {}).items():
        attrs[str(key)] = value
    return {k: redact(v) for k, v in attrs.items() if not _forbidden(k)}


def record(span: Any, attrs: dict[str, Any]) -> None:
    for key, value in attrs.items():
        span.set_attribute(key, value)


TRACER_NAME = "mdr.agent"


def tracer() -> Any:
    """Global-provider tracer; AgentCore Runtime / ADOT configure the provider and exporter."""
    return trace.get_tracer(TRACER_NAME)


def _str_field(source: Any, key: str) -> str:
    value = source.get(key) if isinstance(source, dict) else None
    return value if isinstance(value, str) else ""


def tool_context(ctx: RequestContext, args: Any, result: Any) -> RequestContext:
    """``ctx`` plus the deploymentId / approvalId of a tool call and the executionArn it returned."""
    return ctx.with_(deploymentId=_str_field(args, "deploymentId") or ctx.deploymentId,
                     approvalId=_str_field(args, "approvalId") or ctx.approvalId,
                     executionArn=_str_field(result, "executionArn") or ctx.executionArn)
