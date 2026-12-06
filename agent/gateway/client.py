"""Minimal MCP (JSON-RPC over HTTP) client for AgentCore Gateway.

Only the caller's ``Authorization`` and ``X-Mdr-Session-Id`` headers are forwarded.
Headers are never logged or included in exceptions.
"""

from __future__ import annotations

import itertools
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlparse

HttpPost = Callable[[str, bytes, dict, float], tuple[int, str]]
FORWARDED_HEADERS = ("Authorization", "X-Mdr-Session-Id")
PROTOCOL_VERSION = "2025-03-26"


def urllib_post(url: str, body: bytes, headers: dict, timeout: float) -> tuple[int, str]:
    """Default ``HttpPost``: HTTPS only; returns (status, text) for HTTP errors instead of raising."""
    if not url.startswith("https://"):
        raise ValueError("Gateway URL must be https")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https only)
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise GatewayError("gateway unreachable") from None


class GatewayError(Exception):
    """Gateway call failed. Message never contains headers or credentials."""


class GatewayClient:
    def __init__(self, url: str, http_post: HttpPost, timeout: float = 30.0,
                 client_name: str = "mdr-agent", client_version: str = "1.0") -> None:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("Gateway URL must be https")
        self._url = url
        self._post = http_post
        self._timeout = timeout
        self._client_info = {"name": client_name, "version": client_version}
        self._ids = itertools.count(1)

    @staticmethod
    def forward_headers(inbound: Mapping[str, str] | None) -> dict[str, str]:
        lowered = {str(k).lower(): v for k, v in (inbound or {}).items()}
        return {name: lowered[name.lower()] for name in FORWARDED_HEADERS
                if isinstance(lowered.get(name.lower()), str) and lowered[name.lower()]}

    def _request(self, method: str, params: dict | None, inbound: Mapping[str, str] | None) -> Any:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": next(self._ids), "method": method}
        if params is not None:
            body["params"] = params
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   **self.forward_headers(inbound)}
        status, text = self._post(self._url, json.dumps(body).encode("utf-8"), headers, self._timeout)
        if not 200 <= status < 300:
            raise GatewayError(f"gateway HTTP {status} for {method}")
        message = parse_response(text, body["id"])
        if "error" in message:
            err = message["error"] if isinstance(message["error"], dict) else {}
            raise GatewayError(f"gateway error {err.get('code')}: {err.get('message')}")
        return message.get("result")

    def initialize(self, inbound: Mapping[str, str] | None = None) -> Any:
        return self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                            "clientInfo": self._client_info}, inbound)

    def list_tools(self, inbound: Mapping[str, str] | None = None) -> list[dict]:
        tools: list[dict] = []
        cursor: str | None = None
        while True:
            result = self._request("tools/list", {"cursor": cursor} if cursor else {}, inbound) or {}
            tools.extend(result.get("tools") or [])
            cursor = result.get("nextCursor")
            if not cursor:
                return tools

    def call_tool(self, name: str, arguments: dict | None = None,
                  inbound: Mapping[str, str] | None = None) -> Any:
        return self._request("tools/call", {"name": name, "arguments": arguments or {}}, inbound)


def parse_response(text: str, request_id: Any = None) -> dict:
    """Parse a JSON body or an SSE stream (``data:`` lines) into the JSON-RPC response."""
    stripped = (text or "").strip()
    if not stripped:
        raise GatewayError("empty gateway response")
    candidates: list[str]
    if stripped.startswith("{"):
        candidates = [stripped]
    else:
        candidates = []
        for event in stripped.replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].lstrip(" ") for line in event.split("\n") if line.startswith("data:"))
            if data.strip():
                candidates.append(data)
    fallback: dict | None = None
    for raw in candidates:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(msg, dict) or ("result" not in msg and "error" not in msg):
            continue
        if request_id is None or msg.get("id") == request_id:
            return msg
        fallback = fallback or msg
    if fallback is not None:
        raise GatewayError("gateway response id mismatch")
    raise GatewayError("unparseable gateway response")
