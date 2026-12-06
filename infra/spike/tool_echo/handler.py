"""Spike tool Lambda: reports what the Gateway delivered. Touches no AWS resource.

Returns the target/tool name, the argument keys, and the names (not values) of the
propagated headers. For ``Authorization`` it also returns the unverified ``mdr_role``
and ``token_use`` claims so S3 can confirm which token arrived. The token itself is
never returned or logged.
"""

import base64
import json


def _claims(auth):
    try:
        payload = auth.split()[-1].split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return {"mdr_role": data.get("mdr_role"), "token_use": data.get("token_use")}
    except Exception:  # noqa: BLE001
        return {"mdr_role": None, "token_use": None}


def lambda_handler(event, context):
    custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
    headers = custom.get("bedrockAgentCorePropagatedHeaders") or {}
    if isinstance(headers, str):
        try:
            headers = json.loads(headers)
        except ValueError:
            headers = {}
    lower = {str(k).lower(): v for k, v in headers.items()}
    return {
        "toolName": custom.get("bedrockAgentCoreToolName", ""),
        "argKeys": sorted(event.keys()) if isinstance(event, dict) else [],
        "headerNames": sorted(lower),
        "authorizationClaims": _claims(lower["authorization"]) if "authorization" in lower else None,
        "sessionId": lower.get("x-mdr-session-id", ""),
    }
