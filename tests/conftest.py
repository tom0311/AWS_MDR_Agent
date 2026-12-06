"""Shared pytest configuration.

Isolation rules (Requirement 6.2):
- Remove AWS region, profile and credential variables before any test module is
  imported, and point the AWS config/credentials files at /dev/null, so no test can
  reach a real account and import-time region dependencies surface as failures.
- Tests that need AWS APIs use the ``moto_aws`` fixture, which sets a region and fake
  credentials only for the duration of that test.
"""

from __future__ import annotations

import itertools
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

_AWS_VARS = (
    "AWS_DEFAULT_REGION",
    "AWS_REGION",
    "AWS_PROFILE",
    "AWS_DEFAULT_PROFILE",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_SECURITY_TOKEN",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_ROLE_ARN",
)

for _var in _AWS_VARS:
    os.environ.pop(_var, None)
os.environ["AWS_CONFIG_FILE"] = "/dev/null"
os.environ["AWS_SHARED_CREDENTIALS_FILE"] = "/dev/null"
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"


@pytest.fixture
def state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point MDR_STATE_FILE at a fresh temporary file (not created)."""
    path = tmp_path / "mdr-state.json"
    monkeypatch.setenv("MDR_STATE_FILE", str(path))
    return path


class FakeClock:
    """Monotonic fake clock returning ISO-8601 UTC strings one second apart."""

    def __init__(self, start: int = 1_700_000_000) -> None:
        self._counter = itertools.count(start)
        self.last: float = float(start)

    def now(self) -> float:
        self.last = float(next(self._counter))
        return self.last

    def now_iso(self) -> str:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(self.now(), tz=timezone.utc).isoformat()


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def moto_aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run the test inside moto with a local region and fake credentials."""
    from moto import mock_aws

    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    with mock_aws():
        yield
