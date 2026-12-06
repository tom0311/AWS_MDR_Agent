"""Spike Runtime agent (S2, S3). Standard library only; calls no model.

AgentCore Runtime (HTTP protocol) expects ``GET /ping`` and ``POST /invocations`` on
port 8080 inside its microVM. The 0.0.0.0 bind is inside the Runtime sandbox; the
Runtime's JWT authorizer is the network boundary, so the server itself is not reachable
without a valid Cognito token.

``POST /invocations`` with ``{"tool": "<target>___<name>", "arguments": {...}}`` forwards
the caller's ``Authorization`` header (allowlisted on the Runtime) to the Gateway MCP
endpoint and returns the Gateway's response. ``{"action": "whoami"}`` only reports
whether the header arrived.
"""

import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GATEWAY_URL = os.environ.get("GATEWAY_URL", "")


def _mcp(auth, session, method, params, req_id):
    body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": auth}
    if session:
        headers["X-Mdr-Session-Id"] = session
    req = urllib.request.Request(GATEWAY_URL, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode()
            status = resp.status
    except urllib.error.HTTPError as exc:
        text, status = exc.read().decode(errors="replace"), exc.code
    if text.startswith("event:") or "\ndata:" in text or text.startswith("data:"):
        data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
        text = data[-1] if data else text
    try:
        return status, json.loads(text)
    except ValueError:
        return status, {"raw": text[:2000]}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/ping":
            self._send(200, {"status": "Healthy"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/invocations":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            payload = {}
        auth = self.headers.get("Authorization", "")
        session = self.headers.get("X-Mdr-Session-Id", "")
        if payload.get("action") == "whoami":
            self._send(200, {"authorizationReceived": bool(auth), "sessionHeader": session})
            return
        if not auth or not GATEWAY_URL:
            self._send(400, {"error": "missing authorization or gateway url"})
            return
        _mcp(auth, session, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                           "clientInfo": {"name": "mdr-spike", "version": "0"}}, 1)
        if payload.get("action") == "list":
            status, result = _mcp(auth, session, "tools/list", {}, 2)
        else:
            status, result = _mcp(auth, session, "tools/call",
                                  {"name": payload.get("tool", ""), "arguments": payload.get("arguments", {})}, 2)
        self._send(200, {"gatewayStatus": status, "gateway": result})

    def log_message(self, fmt, *args):  # no request logging (headers carry tokens)
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # inside the Runtime microVM only
