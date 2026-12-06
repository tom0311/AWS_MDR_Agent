"""Unit tests for get_repository (task 3.9; Requirements 3.4, 3.7, 3.8)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from mdr_core.config import Settings
from mdr_core.errors import ConfigError, RepositoryUnavailableError
from mdr_core.repositories import get_repository
from mdr_core.repositories.dynamodb import DynamoDBRepository
from mdr_core.repositories.local_json import LocalJsonRepository

LAMBDA_ENV = {"AWS_LAMBDA_FUNCTION_NAME": "MDR-ApiHandler", "LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb",
              "STATE_TABLE_NAME": "MDR-DeploymentState"}


def test_local_mode_returns_local(tmp_path: Path) -> None:
    repo = get_repository(Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")}))
    assert isinstance(repo, LocalJsonRepository) and repo.path == tmp_path / "s.json"


def test_dynamodb_backend_returns_dynamodb() -> None:
    repo = get_repository(Settings.from_env(LAMBDA_ENV))
    assert isinstance(repo, DynamoDBRepository) and repo.table_name == "MDR-DeploymentState"


def test_lambda_without_backend_is_config_error() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({"AWS_LAMBDA_FUNCTION_NAME": "fn", "LOCAL_MODE": "false"})


def test_lambda_config_never_imports_local_json(tmp_path: Path) -> None:
    state = tmp_path / "never.json"
    code = (
        "import os, sys\n"
        "from mdr_core.config import Settings\n"
        "from mdr_core.repositories import get_repository\n"
        "repo = get_repository(Settings.from_env())\n"
        "assert type(repo).__name__ == 'DynamoDBRepository', type(repo)\n"
        "assert 'mdr_core.repositories.local_json' not in sys.modules\n"
        "print('ok')\n"
    )
    env = {**LAMBDA_ENV, "MDR_STATE_FILE": str(state), "PATH": "/usr/bin:/bin",
           "AWS_CONFIG_FILE": "/dev/null", "AWS_SHARED_CREDENTIALS_FILE": "/dev/null"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert out.returncode == 0 and "ok" in out.stdout, out.stderr
    assert not state.exists()


def test_dynamodb_construction_failure_does_not_fall_back(tmp_path: Path, monkeypatch) -> None:
    state = tmp_path / "s.json"
    settings = Settings.from_env({**LAMBDA_ENV, "STATE_TABLE_NAME": "", "MDR_STATE_FILE": str(state)})
    # Empty table name falls back to the default name in Settings; force the failure directly.
    object.__setattr__(settings, "state_table_name", "")
    called = []
    monkeypatch.setattr(LocalJsonRepository, "__init__", lambda *a, **k: called.append(1))
    with pytest.raises(RepositoryUnavailableError):
        get_repository(settings)
    assert called == [] and not state.exists()
