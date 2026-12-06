"""Property 10: 校验先于 AWS 调用 (task 4.4; Phase 0 scope: API_CONTRACT routes).

Validates: Requirements 5.6, 8.2, 8.3, 8.4
"""

from __future__ import annotations

from unittest.mock import patch

from hypothesis import given, settings

from mdr_core.contract.api_contract import API_CONTRACT
from mdr_core.http.router import HttpRequest, dispatch

from .contract_samples import invalid_requests


def _aws_touching_handlers():
    import boto3

    def handler(op, runtime):
        boto3.client("sts").get_caller_identity()
        return {"reached": True}

    return {r.operation: handler for r in API_CONTRACT}


@settings(max_examples=300)
@given(invalid_requests())
def test_invalid_input_rejected_before_any_aws_call(request_tuple) -> None:
    method, path, raw, query = request_tuple
    with patch("boto3.client") as client, patch("boto3.resource") as resource, \
            patch("boto3.session.Session") as session:
        resp = dispatch(HttpRequest(method=method, path=path, query=query, body=raw, request_id="r"),
                        handlers=_aws_touching_handlers())
    assert resp.status == 400, (request_tuple, resp.body)
    assert resp.body["code"] == "VALIDATION_FAILED"
    client.assert_not_called()
    resource.assert_not_called()
    session.assert_not_called()
