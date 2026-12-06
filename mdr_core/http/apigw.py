"""API Gateway (REST, Lambda proxy) adapter shared by the Lambda handlers."""

from __future__ import annotations

import base64
import json
from typing import Any

from ..errors import to_error_envelope
from .router import HttpRequest, cors_headers, dispatch

FRONTEND_APPROVAL_CHANNEL = "frontend-approval-ui"


def header(headers: dict | None, name: str) -> str | None:
    for key, value in (headers or {}).items():
        if key.lower() == name.lower():
            return value
    return None


def is_proxy_event(event: Any) -> bool:
    return isinstance(event, dict) and "httpMethod" in event


def to_http_request(event: dict) -> HttpRequest:
    body = event.get("body")
    if body is not None and event.get("isBase64Encoded"):
        body = base64.b64decode(body)
    req = HttpRequest(
        method=event.get("httpMethod", ""),
        path=event.get("path", ""),
        query=dict(event.get("queryStringParameters") or {}),
        body=body,
        headers=dict(event.get("headers") or {}),
    )
    rc = event.get("requestContext") or {}
    request_id = rc.get("requestId")
    if request_id:
        req.request_id = request_id
    # Cognito User Pools authorizer output: present only when API Gateway verified the token.
    claims = (rc.get("authorizer") or {}).get("claims")
    if isinstance(claims, dict) and claims.get("sub"):
        req.claims = {str(k): str(v) for k, v in claims.items()}
        # Requests that passed the authorizer of this (frontend) API are the approval UI channel.
        # Agent tools never reach this API: they run behind the AgentCore Gateway (design §13).
        req.channel = FRONTEND_APPROVAL_CHANNEL
    identity = rc.get("identity") or {}
    req.client = {k: v for k, v in (("clientIp", identity.get("sourceIp")),
                                     ("userAgent", identity.get("userAgent"))) if isinstance(v, str) and v}
    return req


def to_proxy_response(status: int, body: dict, headers: dict) -> dict:
    return {"statusCode": status, "headers": headers, "body": json.dumps(body, default=str, ensure_ascii=False)}


def handle_proxy_event(event: dict, *, handlers: dict, get_runtime) -> dict:
    """Run one proxy event through ``dispatch``. ``get_runtime`` failures become an Error_Envelope."""
    req = to_http_request(event)
    try:
        runtime = get_runtime()
    except Exception as exc:  # noqa: BLE001 - configuration or repository construction failure
        status, envelope = to_error_envelope(exc, req.request_id)
        return to_proxy_response(status, envelope, {"Content-Type": "application/json"})
    resp = dispatch(req, handlers=handlers, runtime=runtime)
    headers = {**resp.headers, **cors_headers(header(req.headers, "Origin"), runtime.settings.lambda_allowed_origins)}
    return to_proxy_response(resp.status, resp.body, headers)
