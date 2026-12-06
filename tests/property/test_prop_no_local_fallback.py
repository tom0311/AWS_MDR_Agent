"""Property 24: Lambda 中 DynamoDB 失败不回退本地 (task 7.9).

Validates: Requirements 3.8
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError
from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core import runtime as runtime_mod
from mdr_core.errors import ErrorCode
from mdr_core.http.router import HttpRequest, dispatch
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.services import OPERATIONS

DEP = "deploy-123456789012-us-east-1"

errors = st.one_of(
    st.builds(lambda code: ClientError({"Error": {"Code": code, "Message": "m"}}, "Op"),
              st.sampled_from(["ResourceNotFoundException", "AccessDeniedException",
                               "ProvisionedThroughputExceededException", "InternalServerError"])),
    st.just(EndpointConnectionError(endpoint_url="https://dynamodb.us-east-1.amazonaws.com")),
    st.just(NoCredentialsError()),
)
# Routes that read or write deployment state.
state_requests = st.sampled_from([
    ("GET", "/status/all", None),
    ("GET", "/status/p1", None),
    ("POST", "/auth", {"accountId": "123456789012", "region": "us-east-1"}),
    ("POST", "/deploy/p1", {"deploymentId": DEP}),
    ("GET", "/cleanup/status", None),
])
failure_modes = st.sampled_from(["access", "resource", "missing_table_name"])


@settings(max_examples=100, deadline=None)
@given(errors, state_requests, failure_modes)
def test_dynamodb_failure_never_falls_back(error, request_tuple, mode) -> None:
    method, path, body = request_tuple
    with tempfile.TemporaryDirectory() as d:
        state = Path(d) / "state.json"
        env = {"AWS_LAMBDA_FUNCTION_NAME": "MDR-ApiHandler", "LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb",
               "STATE_TABLE_NAME": "" if mode == "missing_table_name" else "MDR-DeploymentState",
               "MDR_STATE_FILE": str(state), "TEMPLATES_BUCKET": "tpl"}
        table = MagicMock()
        for name in ("get_item", "put_item", "update_item", "scan"):
            getattr(table, name).side_effect = error
        factory = MagicMock()
        if mode == "resource":
            factory.resource.side_effect = error
        else:
            factory.resource.return_value.Table.return_value = table

        local_init = MagicMock(side_effect=AssertionError("LocalJsonRepository must not be constructed"))
        runtime_mod.set_runtime(None)
        try:
            with patch.dict(os.environ, env), \
                    patch("mdr_core.aws.client_factory.AwsClientFactory", return_value=factory), \
                    patch.object(LocalJsonRepository, "__init__", local_init):
                if mode == "missing_table_name":
                    # Settings falls back to the default name; force the empty name the property is about.
                    from mdr_core.config import Settings

                    s = Settings.from_env()
                    object.__setattr__(s, "state_table_name", "")
                    build = lambda: runtime_mod.build_runtime(s)  # noqa: E731
                else:
                    build = runtime_mod.get_runtime
                try:
                    rt = build()
                except Exception as exc:  # construction failure: entry layer returns an envelope
                    from mdr_core.errors import to_error_envelope

                    status, envelope = to_error_envelope(exc)
                else:
                    resp = dispatch(HttpRequest(method=method, path=path,
                                                body=json.dumps(body) if body is not None else None),
                                    handlers=OPERATIONS, runtime=rt)
                    status, envelope = resp.status, resp.body
        finally:
            runtime_mod.set_runtime(None)

        assert status >= 500, envelope
        assert envelope["code"] in {c.value for c in ErrorCode}
        assert set(envelope) <= {"code", "message", "requestId", "error", "details"}
        assert not state.exists()
        local_init.assert_not_called()
