"""Property 13: 工具审计记录完整 (task 13.5).

Validates: Requirements 8.5
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.context import RequestContext
from tests.tools.tool_helpers import ALLOW, UNVERIFIED, call, captured_audit
from tests.unit.svc_helpers import make_runtime
from tools.audit import FIELDS

from .tool_samples import VALID, invalid_tool_calls



class _EmptyClient:
    """AWS client double: every API call returns an empty response, paginators yield nothing.

    A bare MagicMock returns a truthy mock for ``resp.get("NextToken")``, which made the
    Security Hub pagination loop run until memory ran out (seen with --hypothesis-seed=5).
    """

    def get_paginator(self, _name):
        return MagicMock(paginate=MagicMock(return_value=[]))

    def __getattr__(self, _name):
        return lambda *a, **k: {}


def _aws():
    aws = MagicMock()
    aws.client.side_effect = lambda *a, **k: _EmptyClient()
    return aws


ids = st.text(alphabet="abcdef0123456789-", min_size=1, max_size=20)
calls = st.one_of(st.sampled_from(sorted(VALID.items())), invalid_tool_calls())


@settings(max_examples=60, deadline=None)
@given(calls, ids, ids, st.sampled_from(["deny", "allow", "unauthenticated"]))
def test_exactly_one_matching_audit_record(case, request_id, session_id, mode) -> None:
    name, args = case
    ctx = RequestContext(requestId=request_id, sessionId=session_id)
    kw = {"approvals": ALLOW} if mode == "allow" else {"identity": UNVERIFIED} if mode == "unauthenticated" else {}
    with tempfile.TemporaryDirectory() as d, captured_audit() as records:
        call(name, args, make_runtime(Path(d), aws=_aws()), ctx=ctx, **kw)
    assert len(records) == 1
    rec = records[0]
    assert set(rec) == set(FIELDS)
    assert (rec["requestId"], rec["sessionId"]) == (request_id, session_id)
    assert rec["actorId"] == ("" if mode == "unauthenticated" else "user-1")
    expected_approval = args.get("approvalId", "") if isinstance(args, dict) and isinstance(args.get("approvalId"), str) \
        else ""
    assert rec["approvalId"] == expected_approval
    assert rec["outcome"] in ("success", "denied", "error")
