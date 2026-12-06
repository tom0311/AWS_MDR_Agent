"""Protocol-neutral HTTP dispatch (Requirements 5.4, 5.6).

Dev_Server and the Lambda handlers convert their native request into ``HttpRequest``,
call ``dispatch``, and serialise the returned ``HttpResponse``. Order of work:

1. match a route in ``API_CONTRACT`` (unknown method/path -> 404 NOT_FOUND);
2. validate path parameters, query string and JSON body against the route schemas
   (any failure -> 400 VALIDATION_FAILED, the handler is not called, so no AWS call
   happens);
3. call ``handlers[route.operation]``;
4. turn any exception into an Error_Envelope via ``to_error_envelope``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..context import RequestContext
from ..contract.api_contract import Route, find_route
from ..contract.validation import first_error
from ..errors import ErrorCode, MdrError, NotFoundError, ValidationError, to_error_envelope

JSON_HEADERS = {"Content-Type": "application/json"}


@dataclass
class HttpRequest:
    method: str
    path: str  # without the /api prefix
    query: dict[str, str] = field(default_factory=dict)
    body: bytes | str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Set only by the API Gateway adapter from the Cognito authorizer result (never from the
    # request itself). Default: no verified claims and the untrusted "agent" channel.
    claims: dict[str, str] = field(default_factory=dict)
    channel: str = "agent"
    client: dict[str, str] = field(default_factory=dict)  # sourceIp / userAgent, audit only


@dataclass
class HttpResponse:
    status: int
    body: dict
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class OperationRequest:
    """What a handler receives: validated input plus the request context."""

    route: Route
    path_params: dict[str, str]
    query: dict[str, str]
    body: dict
    ctx: RequestContext
    headers: dict[str, str]
    claims: dict[str, str] = field(default_factory=dict)
    channel: str = "agent"
    client: dict[str, str] = field(default_factory=dict)


Handler = Callable[[OperationRequest, Any], Any]


def _parse_body(raw: bytes | str | None) -> Any:
    if raw is None:
        return {}
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    if text.strip() == "":
        return {}
    try:
        return json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValidationError("请求体不是合法的 JSON。", details={"field": "body"}) from exc


def _check(value: Any, schema: dict | None, root: str) -> None:
    if schema is None:
        return
    err = first_error(value, schema, root)
    if err:
        path, _reason = err
        raise ValidationError(f"请求参数校验失败：{path}", details={"field": path})


def _context(req: HttpRequest, query: dict, body: Any) -> RequestContext:
    dep = ""
    if isinstance(body, dict) and isinstance(body.get("deploymentId"), str):
        dep = body["deploymentId"]
    elif isinstance(query.get("deploymentId"), str):
        dep = query["deploymentId"]
    return RequestContext(requestId=req.request_id, deploymentId=dep)


def _normalise_result(result: Any) -> tuple[int, dict]:
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], int):
        status, body = result
    else:
        status, body = 200, result
    if not isinstance(body, dict):
        raise MdrError(code=ErrorCode.INTERNAL_ERROR)
    return status, body


def dispatch(req: HttpRequest, *, handlers: Mapping[str, Handler], runtime: Any = None) -> HttpResponse:
    try:
        found = find_route(req.method, req.path)
        if found is None:
            raise NotFoundError("请求的接口不存在。")
        route, path_params = found

        for name, schema in route.path_params.items():
            _check(path_params.get(name), schema, f"path.{name}")
        query = dict(req.query or {})
        _check(query, route.query_schema, "query")

        body: Any = {}
        if route.method == "POST":
            body = _parse_body(req.body)
            _check(body, route.request_schema if route.request_schema is not None else {"type": "object"}, "body")

        handler = handlers.get(route.operation)
        if handler is None:
            raise MdrError(code=ErrorCode.INTERNAL_ERROR)
        op = OperationRequest(route=route, path_params=path_params, query=query, body=body,
                              ctx=_context(req, query, body), headers=dict(req.headers or {}),
                              claims=dict(req.claims or {}), channel=req.channel, client=dict(req.client or {}))
        status, out = _normalise_result(handler(op, runtime))
        return HttpResponse(status=status, body=out, headers=dict(JSON_HEADERS))
    except Exception as exc:  # noqa: BLE001 - every failure becomes an Error_Envelope
        status, envelope = to_error_envelope(exc, req.request_id)
        return HttpResponse(status=status, body=envelope, headers=dict(JSON_HEADERS))


def cors_headers(origin: str | None, allowed: tuple[str, ...] | list[str]) -> dict[str, str]:
    """CORS response headers: echo ``origin`` only when it is exactly in ``allowed``."""
    if not origin or origin not in allowed:
        return {}
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Headers": "Content-Type,Authorization",
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        "Vary": "Origin",
    }
