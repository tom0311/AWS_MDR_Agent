"""Property 11: Dev_Server CORS 来源限定 (task 9.2).

Validates: Requirements 7.4
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

import dev_server
from mdr_core.config import Settings

hosts = st.sampled_from(["localhost", "127.0.0.1", "ui.example.com", "evil.example.com", "localhost.evil.com"])
origins = st.builds(lambda scheme, host, port: f"{scheme}://{host}{port}", st.sampled_from(["http", "https"]), hosts,
                    st.sampled_from(["", ":5173", ":3000", ":8443"]))


@settings(max_examples=60, deadline=None)
@given(configured=st.one_of(st.none(), st.lists(origins, min_size=1, max_size=3, unique=True)), origin=origins)
def test_allow_origin_iff_configured(configured, origin) -> None:
    allowed = configured if configured is not None else ["http://localhost:5173"]
    env = {"MDR_ENABLE_DESTRUCTIVE_API": "true"}
    if configured is not None:
        env["MDR_ALLOWED_ORIGINS"] = ",".join(configured)
    with tempfile.TemporaryDirectory() as d:
        env["MDR_STATE_FILE"] = str(Path(d) / "s.json")
        client = TestClient(dev_server.create_app(Settings.from_env(env)))
        pre = client.options("/api/status/all", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
        real = client.get("/api/status/all", headers={"Origin": origin})
    expected = origin in allowed
    for resp in (pre, real):
        header = resp.headers.get("access-control-allow-origin")
        assert (header == origin) if expected else (header is None)
