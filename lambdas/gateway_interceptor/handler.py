"""AgentCore Gateway REQUEST interceptor: forwards the caller's Authorization to the tool Lambdas.

``Authorization`` is a restricted header and cannot be allowlisted on a Gateway Target
(spike S3: "Header 'Authorization' is restricted and cannot be configured"). With
``passRequestHeaders=true`` the Gateway hands this interceptor the inbound headers; headers
it sets on ``transformedGatewayRequest`` reach the Target. The tool Lambdas then verify the
JWT themselves (``tools/identity.py``), so this function only copies headers and never
makes an authorization decision.

Only ``Authorization`` and ``X-Mdr-Session-Id`` are forwarded. The MCP body passes through
unchanged. Headers are never logged.
"""

from __future__ import annotations

FORWARDED = {"authorization": "Authorization", "x-mdr-session-id": "X-Mdr-Session-Id"}


def lambda_handler(event, context=None):
    mcp = event.get("mcp") if isinstance(event, dict) else None
    request = (mcp or {}).get("gatewayRequest") or {}
    incoming = request.get("headers") or {}
    lower = {str(k).lower(): v for k, v in incoming.items()} if isinstance(incoming, dict) else {}
    headers = {name: lower[key] for key, name in FORWARDED.items() if isinstance(lower.get(key), str)}
    return {
        "interceptorOutputVersion": "1.0",
        "mcp": {"transformedGatewayRequest": {"headers": headers, "body": request.get("body")}},
    }
