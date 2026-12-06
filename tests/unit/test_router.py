"""Unit tests for mdr_core.http.router (task 4.3; Requirements 5.4, 5.6)."""

from __future__ import annotations

import json

import pytest

from mdr_core.errors import ConflictError
from mdr_core.http.router import HttpRequest, cors_headers, dispatch

DEP = "deploy-123456789012-us-east-1"
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"


class Recorder(dict):
    def __init__(self, result=None, exc=None):
        super().__init__()
        self.calls = []
        self.result = result if result is not None else {"ok": True}
        self.exc = exc

    def __missing__(self, key):
        def handler(op, runtime):
            self.calls.append((key, op))
            if self.exc:
                raise self.exc
            return self.result
        return handler

    def get(self, key, default=None):  # dispatch uses .get
        return self[key]


def req(method, path, body=None, query=None):
    raw = json.dumps(body) if isinstance(body, (dict, list)) else body
    return HttpRequest(method=method, path=path, query=query or {}, body=raw, request_id="req-1")


def test_routes_to_handler_with_validated_input() -> None:
    h = Recorder()
    resp = dispatch(req("POST", "/deploy/p2", {"deploymentId": DEP, "params": {"fsbp": "true"}}), handlers=h)
    assert resp.status == 200 and resp.body == {"ok": True}
    name, op = h.calls[0]
    assert name == "deploy_phase" and op.path_params == {"phase": "p2"}
    assert op.body["params"] == {"fsbp": "true"} and op.ctx.deploymentId == DEP and op.ctx.requestId == "req-1"
    assert resp.headers["Content-Type"] == "application/json"


def test_handler_can_return_status() -> None:
    h = Recorder(result=(202, {"status": "running"}))
    assert dispatch(req("POST", "/deploy/p4", {"deploymentId": DEP, "params": {}}), handlers=h).status == 202


@pytest.mark.parametrize("method,path", [("GET", "/nope"), ("DELETE", "/cleanup"), ("GET", "/auth")])
def test_not_found(method, path) -> None:
    h = Recorder()
    resp = dispatch(req(method, path), handlers=h)
    assert resp.status == 404 and resp.body["code"] == "NOT_FOUND" and not h.calls


@pytest.mark.parametrize("method,path,body,query,field", [
    ("POST", "/deploy/p9", {"deploymentId": DEP}, None, "path.phase"),
    ("POST", "/deploy/p1", {}, None, "body.deploymentId"),
    ("POST", "/deploy/p1", {"deploymentId": DEP, "x": 1}, None, "body.x"),
    ("POST", "/deploy/p1", "{not json", None, "body"),
    ("POST", "/deploy/p1", "[1,2]", None, "body"),
    ("GET", "/status/all", None, {"deploymentId": "bad"}, "query.deploymentId"),
    ("GET", "/check/p1", None, {"debug": "1"}, "query.debug"),
    ("GET", "/status/p7", None, None, "path.phase"),
])
def test_validation_failures_do_not_call_handler(method, path, body, query, field) -> None:
    h = Recorder()
    resp = dispatch(req(method, path, body, query), handlers=h)
    assert resp.status == 400 and resp.body["code"] == "VALIDATION_FAILED"
    assert resp.body["details"]["field"] == field
    assert not h.calls


def test_empty_post_body_is_empty_object() -> None:
    h = Recorder()
    assert dispatch(req("POST", "/cleanup/retry", None), handlers=h).status == 200
    assert dispatch(req("POST", "/sns/test", ""), handlers=h).status == 200


def test_get_ignores_body() -> None:
    h = Recorder()
    assert dispatch(req("GET", "/check/p1", "garbage"), handlers=h).status == 200


def test_handler_exceptions_become_envelopes() -> None:
    resp = dispatch(req("POST", "/cleanup", {}), handlers=Recorder(exc=ConflictError("清理任务已在进行中。")))
    assert resp.status == 409 and resp.body["code"] == "CONFLICT" and resp.body["requestId"] == "req-1"
    resp = dispatch(req("GET", "/check/p1"), handlers=Recorder(exc=RuntimeError(f"boom {SECRET}")))
    assert resp.status == 500 and SECRET not in json.dumps(resp.body)


def test_non_dict_result_is_internal_error() -> None:
    assert dispatch(req("GET", "/check/p1"), handlers=Recorder(result=["x"])).status == 500


def test_missing_handler_is_internal_error() -> None:
    assert dispatch(req("GET", "/check/p1"), handlers={}).status == 500


def test_cors_headers() -> None:
    allowed = ("http://localhost:5173",)
    assert cors_headers("http://localhost:5173", allowed)["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert cors_headers("http://evil.example.com", allowed) == {}
    assert cors_headers(None, allowed) == {}
    assert cors_headers("http://localhost:5173", ()) == {}
