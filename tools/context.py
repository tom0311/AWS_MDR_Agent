"""Request context for a Gateway Lambda Target invocation.

AgentCore Gateway passes the tool arguments as ``event`` and metadata in
``context.client_context.custom``:

- ``bedrockAgentCoreToolName``: ``<TargetName>___<toolName>``
- ``bedrockAgentCoreAwsRequestId``, ``bedrockAgentCoreMcpMessageId``, ``bedrockAgentCoreGatewayId``,
  ``bedrockAgentCoreTargetId``
- ``bedrockAgentCorePropagatedHeaders``: only headers the Target allowlists; a dict
  (``JSON_NESTED``, default) or a JSON string (``JSON_STRING``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from mdr_core.context import RequestContext
from mdr_core.errors import NotFoundError, ValidationError

DELIMITER = "___"
SESSION_HEADER = "x-mdr-session-id"


@dataclass(frozen=True)
class GatewayCall:
    target: str
    tool: str
    ctx: RequestContext
    headers: dict[str, str] = field(default_factory=dict)


def _custom(context: Any) -> dict:
    client_context = getattr(context, "client_context", None)
    custom = getattr(client_context, "custom", None)
    return custom if isinstance(custom, dict) else {}


def _headers(raw: Any) -> dict[str, str]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as exc:
            raise ValidationError("请求头格式无效。") from exc
    if not isinstance(raw, dict):
        return {}
    return {str(k).lower(): str(v) for k, v in raw.items()}


def from_lambda(event: Any, context: Any, *, expected_target: str) -> GatewayCall:
    custom = _custom(context)
    full = custom.get("bedrockAgentCoreToolName", "")
    if not isinstance(full, str) or DELIMITER not in full:
        raise NotFoundError("缺少工具名。")
    target, tool = full.split(DELIMITER, 1)
    if not expected_target or target != expected_target:
        # A tool registered on the wrong Target must not run with this Lambda's role.
        raise NotFoundError("工具不属于本 Target。")
    headers = _headers(custom.get("bedrockAgentCorePropagatedHeaders"))
    request_id = str(custom.get("bedrockAgentCoreAwsRequestId") or getattr(context, "aws_request_id", "") or "")
    ctx = RequestContext(
        requestId=request_id or RequestContext().requestId,
        sessionId=headers.get(SESSION_HEADER, "")[:128],
        deploymentId=event.get("deploymentId", "") if isinstance(event, dict) and
        isinstance(event.get("deploymentId"), str) else "",
    )
    return GatewayCall(target=target, tool=tool, ctx=ctx, headers=headers)
