"""Unit tests for mdr_core.config (task 2.7; Requirements 3.4, 3.7, 4.3, 7.3, 7.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mdr_core.config import DEFAULT_STATE_FILE, Settings, select_backend
from mdr_core.errors import ConfigError

LAMBDA = {"AWS_LAMBDA_FUNCTION_NAME": "MDR-ApiHandler"}


@pytest.mark.parametrize(
    "env,expected",
    [
        ({}, "local"),
        ({"LOCAL_MODE": "true"}, "local"),
        ({"LOCAL_MODE": "false"}, "local"),
        ({"LOCAL_MODE": "false", "STATE_BACKEND": "local"}, "local"),
        ({"LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb"}, "dynamodb"),
        ({"LOCAL_MODE": "FALSE", "STATE_BACKEND": "DynamoDB"}, "dynamodb"),
        ({"LOCAL_MODE": "true", "STATE_BACKEND": "dynamodb"}, "local"),
        ({**LAMBDA, "LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb"}, "dynamodb"),
        ({**LAMBDA, "STATE_BACKEND": "local"}, "local"),
    ],
)
def test_select_backend(env, expected) -> None:
    assert select_backend(env) == expected


@pytest.mark.parametrize("backend", ["", "sqlite", "dynamo"])
def test_lambda_without_explicit_backend_raises(backend: str) -> None:
    with pytest.raises(ConfigError):
        select_backend({**LAMBDA, "LOCAL_MODE": "false", "STATE_BACKEND": backend})


def test_defaults() -> None:
    s = Settings.from_env({})
    assert s.local_mode is True
    assert s.state_backend == "local"
    assert s.dev_host == "127.0.0.1"
    assert s.dev_port == 3001
    assert s.dev_allowed_origins == ("http://localhost:5173",)
    assert s.lambda_allowed_origins == ()
    assert s.enable_destructive_api is False
    assert s.state_table_name == "MDR-DeploymentState"
    assert s.state_file == DEFAULT_STATE_FILE
    assert s.dev_host_is_loopback


def test_overrides(tmp_path: Path) -> None:
    s = Settings.from_env({
        "LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb", "STATE_TABLE_NAME": "T",
        "MDR_STATE_FILE": str(tmp_path / "s.json"), "MDR_DEV_HOST": "10.0.0.5", "MDR_DEV_PORT": "8080",
        "MDR_ALLOWED_ORIGINS": "http://localhost:5173, https://ui.example.com",
        "ALLOWED_ORIGINS": "https://bucket.s3.us-east-1.amazonaws.com",
        "MDR_ENABLE_DESTRUCTIVE_API": "true", "TEMPLATES_BUCKET": "tpl",
    })
    assert s.local_mode is False and s.state_backend == "dynamodb" and s.state_table_name == "T"
    assert s.state_file == tmp_path / "s.json"
    assert (s.dev_host, s.dev_port) == ("10.0.0.5", 8080) and not s.dev_host_is_loopback
    assert s.dev_allowed_origins == ("http://localhost:5173", "https://ui.example.com")
    assert s.lambda_allowed_origins == ("https://bucket.s3.us-east-1.amazonaws.com",)
    assert s.enable_destructive_api is True and s.templates_bucket == "tpl"


@pytest.mark.parametrize("key", ["MDR_ALLOWED_ORIGINS", "ALLOWED_ORIGINS"])
@pytest.mark.parametrize("value", ["*", "http://localhost:5173,*", "https://*.example.com"])
def test_wildcard_origin_rejected(key: str, value: str) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({key: value})


@pytest.mark.parametrize("value", ["localhost:5173", "http://localhost:5173/"])
def test_malformed_origin_rejected(value: str) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({"MDR_ALLOWED_ORIGINS": value})


@pytest.mark.parametrize("env", [{"MDR_DEV_PORT": "abc"}, {"MDR_DEV_PORT": "70000"},
                                 {"MDR_ENABLE_DESTRUCTIVE_API": "maybe"}])
def test_invalid_values_rejected(env) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env(env)
