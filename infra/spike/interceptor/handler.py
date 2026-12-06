"""Spike Gateway REQUEST interceptor (S3).

Authorization cannot be allowlisted for propagation on a Gateway Target; the docs say it
is forwarded when an interceptor provides it. This interceptor passes the MCP body
through unchanged and puts the caller's Authorization and X-Mdr-Session-Id headers on
the transformed request. It never logs headers.
"""


def lambda_handler(event, context):
    request = (event.get("mcp") or {}).get("gatewayRequest") or {}
    incoming = {str(k).lower(): v for k, v in (request.get("headers") or {}).items()}
    headers = {}
    if "authorization" in incoming:
        headers["Authorization"] = incoming["authorization"]
    if "x-mdr-session-id" in incoming:
        headers["X-Mdr-Session-Id"] = incoming["x-mdr-session-id"]
    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {"transformedGatewayRequest": {"headers": headers, "body": request.get("body")}},
    }
