"""Settings and state backend selection (Requirements 3.4, 3.7, 4.3, 7.3, 7.4)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .errors import ConfigError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_FILE = PROJECT_ROOT / ".mdr-state.json"
DEFAULT_DEV_HOST = "127.0.0.1"
DEFAULT_DEV_PORT = 3001
DEFAULT_DEV_ORIGINS = ("http://localhost:5173",)
DEFAULT_TABLE_NAME = "MDR-DeploymentState"

Backend = Literal["local", "dynamodb"]

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{key} 必须为 true 或 false。")


def is_local_mode(env: Mapping[str, str]) -> bool:
    """``LOCAL_MODE`` defaults to true; only the literal ``false`` disables it (dev_server behaviour)."""
    return env.get("LOCAL_MODE", "true").strip().lower() != "false"


def select_backend(env: Mapping[str, str]) -> Backend:
    """Choose the state backend.

    - ``STATE_BACKEND=local`` or LOCAL_MODE enabled -> local
    - otherwise ``STATE_BACKEND=dynamodb`` -> dynamodb
    - otherwise, inside Lambda (``AWS_LAMBDA_FUNCTION_NAME`` set) -> ConfigError; never an implicit local file
    - otherwise -> local
    """
    backend = env.get("STATE_BACKEND", "").strip().lower()
    if backend == "local" or is_local_mode(env):
        return "local"
    if backend == "dynamodb":
        return "dynamodb"
    if env.get("AWS_LAMBDA_FUNCTION_NAME"):
        raise ConfigError("Lambda 中 STATE_BACKEND 必须设置为 dynamodb。")
    return "local"


def parse_origins(raw: str | None, *, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    if raw is None or raw.strip() == "":
        return default
    origins = tuple(o.strip() for o in raw.split(",") if o.strip())
    if any("*" in o for o in origins):
        raise ConfigError(f"{key} 不允许使用通配符 *。")
    for origin in origins:
        if not origin.startswith(("http://", "https://")) or origin.endswith("/"):
            raise ConfigError(f"{key} 中的来源格式无效：{origin}")
    return origins


@dataclass(frozen=True)
class Settings:
    local_mode: bool = True
    state_backend: Backend = "local"
    state_table_name: str = DEFAULT_TABLE_NAME
    state_file: Path = DEFAULT_STATE_FILE
    dev_host: str = DEFAULT_DEV_HOST
    dev_port: int = DEFAULT_DEV_PORT
    dev_allowed_origins: tuple[str, ...] = DEFAULT_DEV_ORIGINS
    lambda_allowed_origins: tuple[str, ...] = ()
    enable_destructive_api: bool = False
    templates_bucket: str = ""
    in_lambda: bool = False
    project_root: Path = field(default=PROJECT_ROOT)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        port_raw = env.get("MDR_DEV_PORT", "").strip()
        try:
            port = int(port_raw) if port_raw else DEFAULT_DEV_PORT
        except ValueError as exc:
            raise ConfigError("MDR_DEV_PORT 必须为整数。") from exc
        if not 1 <= port <= 65535:
            raise ConfigError("MDR_DEV_PORT 超出范围。")
        state_file = env.get("MDR_STATE_FILE", "").strip()
        return cls(
            local_mode=is_local_mode(env),
            state_backend=select_backend(env),
            state_table_name=env.get("STATE_TABLE_NAME", "").strip() or DEFAULT_TABLE_NAME,
            state_file=Path(state_file) if state_file else DEFAULT_STATE_FILE,
            dev_host=env.get("MDR_DEV_HOST", "").strip() or DEFAULT_DEV_HOST,
            dev_port=port,
            dev_allowed_origins=parse_origins(env.get("MDR_ALLOWED_ORIGINS"), key="MDR_ALLOWED_ORIGINS",
                                              default=DEFAULT_DEV_ORIGINS),
            lambda_allowed_origins=parse_origins(env.get("ALLOWED_ORIGINS"), key="ALLOWED_ORIGINS", default=()),
            enable_destructive_api=_bool(env, "MDR_ENABLE_DESTRUCTIVE_API", False),
            templates_bucket=env.get("TEMPLATES_BUCKET", "").strip(),
            in_lambda=bool(env.get("AWS_LAMBDA_FUNCTION_NAME")),
        )

    @property
    def dev_host_is_loopback(self) -> bool:
        return self.dev_host in {"127.0.0.1", "localhost", "::1"}
