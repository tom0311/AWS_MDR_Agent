"""Property 9: Error_Envelope 不泄漏 (task 2.5, function level; task 4.5 extends to dispatch).

Validates: Requirements 5.4, 5.5, 13.1
"""

from __future__ import annotations

import json

from botocore.exceptions import ClientError
from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.errors import (
    DETAIL_KEYS,
    ErrorCode,
    MdrError,
    RepositoryUnavailableError,
    to_error_envelope,
)

from .strategies import credential_values, safe_text

ALLOWED_TOP = {"code", "message", "requestId", "error", "details"}
TRACEBACK = 'Traceback (most recent call last):\n  File "/var/task/x.py", line 1, in <module>'


def _messages():
    return st.builds(
        lambda prefix, cred, suffix, tb: f"{prefix} {cred} {suffix}" + (f"\n{TRACEBACK}" if tb else ""),
        safe_text, credential_values, safe_text, st.booleans(),
    )


@st.composite
def exceptions(draw):
    msg = draw(_messages())
    kind = draw(st.sampled_from(["runtime", "value", "key", "client", "mdr", "repo"]))
    if kind == "runtime":
        return RuntimeError(msg), msg
    if kind == "value":
        return ValueError(msg), msg
    if kind == "key":
        return KeyError(msg), msg
    if kind == "client":
        code = draw(st.sampled_from(["AccessDenied", "ThrottlingException", "ValidationError", "X"]))
        return ClientError({"Error": {"Code": code, "Message": msg}}, "Op"), msg
    if kind == "repo":
        return RepositoryUnavailableError(), msg
    code = draw(st.sampled_from(list(ErrorCode)))
    details = draw(st.dictionaries(st.sampled_from(sorted(DETAIL_KEYS) + ["raw", "trace"]), st.just(msg), max_size=3))
    # A service author passing raw text as the message is the failure we guard against.
    return MdrError(msg, code=code, details=details), msg


@settings(max_examples=200)
@given(exceptions(), st.text(alphabet="abcdef0123456789-", min_size=1, max_size=36))
def test_envelope_never_leaks(exc_and_msg, request_id) -> None:
    exc, raw = exc_and_msg
    status, body = to_error_envelope(exc, request_id)

    assert set(body) <= ALLOWED_TOP
    assert {"code", "message", "requestId", "error"} <= set(body)
    assert body["code"] in {c.value for c in ErrorCode}
    assert body["error"] == body["message"]
    assert body["requestId"] == request_id
    assert set(body.get("details", {})) <= DETAIL_KEYS
    assert 400 <= status <= 599

    dumped = json.dumps(body, ensure_ascii=False)
    assert "Traceback" not in dumped
    # The embedded credential never appears.
    for token in raw.split():
        if len(token) >= 20 and any(c.isupper() for c in token) and any(c.isdigit() for c in token):
            assert token not in dumped
    if not isinstance(exc, MdrError):
        assert raw not in dumped


# ─── task 4.5: the same property through dispatch ──────────────────────────
from mdr_core.contract.api_contract import API_CONTRACT  # noqa: E402
from mdr_core.http.router import HttpRequest, dispatch  # noqa: E402

from .contract_samples import valid_requests  # noqa: E402


@settings(max_examples=200)
@given(exceptions(), valid_requests)
def test_dispatch_envelope_never_leaks(exc_and_msg, request_tuple) -> None:
    exc, raw = exc_and_msg
    method, path, body, query = request_tuple

    def boom(op, runtime):
        raise exc

    resp = dispatch(
        HttpRequest(method=method, path=path, query=query, body=json.dumps(body) if body is not None else None,
                    request_id="req-prop"),
        handlers={r.operation: boom for r in API_CONTRACT},
    )
    assert set(resp.body) <= ALLOWED_TOP
    assert resp.body["code"] in {c.value for c in ErrorCode}
    assert resp.body["error"] == resp.body["message"] and resp.body["requestId"] == "req-prop"
    dumped = json.dumps(resp.body, ensure_ascii=False)
    assert "Traceback" not in dumped
    for token in raw.split():
        if len(token) >= 20 and any(c.isupper() for c in token) and any(c.isdigit() for c in token):
            assert token not in dumped
