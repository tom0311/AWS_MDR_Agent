"""Property 8: LOCAL_MODE 不访问 AWS (task 7.8).

Validates: Requirements 2.8
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.config import Settings
from mdr_core.http.router import HttpRequest, dispatch
from mdr_core.runtime import build_runtime
from mdr_core.services import OPERATIONS

from .contract_samples import valid_requests


@settings(max_examples=150, deadline=None)
@given(st.lists(valid_requests, min_size=1, max_size=6))
def test_local_mode_never_touches_aws(requests) -> None:
    with tempfile.TemporaryDirectory() as d, \
            patch("boto3.client") as client, patch("boto3.resource") as resource, \
            patch("boto3.session.Session") as session:
        rt = build_runtime(Settings.from_env({"MDR_STATE_FILE": str(Path(d) / "s.json"),
                                              "MDR_ENABLE_DESTRUCTIVE_API": "true"}))
        for method, path, body, query in requests:
            resp = dispatch(HttpRequest(method=method, path=path, query=query,
                                        body=json.dumps(body) if body is not None else None),
                            handlers=OPERATIONS, runtime=rt)
            assert resp.status < 500, (path, resp.body)
        assert rt.aws.calls == []
    client.assert_not_called()
    resource.assert_not_called()
    session.assert_not_called()
