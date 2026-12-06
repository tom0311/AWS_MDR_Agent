"""Dev_Server adapter configuration (task 9.1; Requirements 2.2, 5.3, 7.3, 7.4, 13.4)."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dev_server
from mdr_core.config import Settings
from mdr_core.contract.api_contract import API_CONTRACT
from mdr_core.errors import ConfigError
from mdr_core.redaction import RedactingLogFilter

ROOT = Path(__file__).resolve().parents[2]


def settings(tmp_path, **env):
    return Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json"), "MDR_ENABLE_DESTRUCTIVE_API": "true", **env})


def test_default_bind_is_loopback(tmp_path) -> None:
    s = settings(tmp_path)
    assert (s.dev_host, s.dev_port) == ("127.0.0.1", 3001)
    dev_server.check_bind(s)


def test_non_loopback_refused_in_cloud_mode(tmp_path) -> None:
    with pytest.raises(ConfigError):
        dev_server.check_bind(settings(tmp_path, MDR_DEV_HOST="0.0.0.0", LOCAL_MODE="false"))
    dev_server.check_bind(settings(tmp_path, MDR_DEV_HOST="0.0.0.0"))  # LOCAL_MODE: warning only


def test_wildcard_origin_fails_at_startup() -> None:
    env = {"PATH": "/usr/bin:/bin", "MDR_ALLOWED_ORIGINS": "*", "AWS_CONFIG_FILE": "/dev/null",
           "AWS_SHARED_CREDENTIALS_FILE": "/dev/null"}
    out = subprocess.run([sys.executable, "-c", "import dev_server"], cwd=ROOT, env=env, capture_output=True,
                         text=True)
    assert out.returncode != 0 and "ConfigError" in out.stderr


def test_routes_equal_contract(tmp_path) -> None:
    app = dev_server.create_app(settings(tmp_path))
    routes = {(m, r.path.removeprefix("/api")) for r in app.routes if hasattr(r, "methods")
              for m in r.methods if m != "HEAD"}
    assert routes == {(r.method, r.path) for r in API_CONTRACT}


def test_no_docs_routes(tmp_path) -> None:
    client = TestClient(dev_server.create_app(settings(tmp_path)))
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_root_handlers_have_redacting_filter(tmp_path) -> None:
    dev_server.create_app(settings(tmp_path))
    handlers = logging.getLogger().handlers
    assert handlers and all(any(isinstance(f, RedactingLogFilter) for f in h.filters) for h in handlers)


def test_cors_only_configured_origin(tmp_path) -> None:
    client = TestClient(dev_server.create_app(settings(tmp_path)))
    ok = client.options("/api/status/all", headers={"Origin": "http://localhost:5173",
                                                     "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.get("/api/status/all", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers


def test_error_envelope_through_server(tmp_path) -> None:
    client = TestClient(dev_server.create_app(settings(tmp_path)))
    resp = client.post("/api/deploy/p1", json={})
    assert resp.status_code == 400 and resp.json()["code"] == "VALIDATION_FAILED"
    assert client.get("/api/nope").status_code == 404


def test_legacy_globals_removed() -> None:
    source = (ROOT / "dev_server.py").read_text(encoding="utf-8")
    for name in ("_local_state", "_cleanup_state", "boto3.client(", 'host="0.0.0.0"', 'allow_origins=["*"]'):
        assert name not in source
