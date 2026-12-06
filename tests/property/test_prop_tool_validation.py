"""Property 10 (tool layer): 校验先于 AWS 调用 (task 13.3).

Validates: Requirements 5.6, 8.2, 8.3, 8.4
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from hypothesis import given, settings

from tests.tools.tool_helpers import ALLOW, call
from tests.unit.svc_helpers import make_runtime

from .tool_samples import invalid_tool_calls


@settings(max_examples=100, deadline=None)
@given(invalid_tool_calls())
def test_invalid_tool_input_rejected_before_aws(case) -> None:
    name, args = case
    aws = MagicMock()
    with tempfile.TemporaryDirectory() as d, patch("boto3.client") as client, patch("boto3.session.Session") as sess:
        rt = make_runtime(Path(d), aws=aws)
        res = call(name, args, rt, approvals=ALLOW)  # even with approvals allowed, validation comes first
    assert res["ok"] is False, case
    assert res["error"]["code"] in ("VALIDATION_FAILED", "UNAUTHORIZED"), (case, res)
    aws.client.assert_not_called()
    aws.resource.assert_not_called()
    client.assert_not_called()
    sess.assert_not_called()
