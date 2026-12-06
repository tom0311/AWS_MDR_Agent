"""Gateway REQUEST interceptor: forwards only Authorization and X-Mdr-Session-Id."""

from lambdas.gateway_interceptor.handler import lambda_handler


def _event(headers, body=None):
    return {"interceptorInputVersion": "1.0",
            "mcp": {"gatewayRequest": {"headers": headers, "body": body}}}


def test_forwards_authorization_and_session_header_case_insensitively():
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "x"}}
    out = lambda_handler(_event({"authorization": "Bearer t", "X-MDR-Session-Id": "s1",
                                 "Cookie": "c", "X-Other": "o"}, body))
    assert out["interceptorOutputVersion"] == "1.0"
    req = out["mcp"]["transformedGatewayRequest"]
    assert req["headers"] == {"Authorization": "Bearer t", "X-Mdr-Session-Id": "s1"}
    assert req["body"] == body


def test_missing_or_malformed_input_forwards_nothing():
    for event in ({}, {"mcp": None}, _event(None), _event("bad"), _event({"Authorization": 123}), "x"):
        out = lambda_handler(event)
        assert out["mcp"]["transformedGatewayRequest"]["headers"] == {}
