"""Shared helpers for service unit tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.config import Settings
from mdr_core.http.router import HttpRequest, dispatch
from mdr_core.orchestration.stack_ops import LocalFileTemplateSource
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.runtime import Runtime

ROOT = Path(__file__).resolve().parents[2]
DEP = "deploy-123456789012-us-east-1"


def make_runtime(tmp_path: Path, aws: Any = None, **kw) -> Runtime:
    rt = Runtime(
        settings=Settings.from_env({"LOCAL_MODE": "false", "MDR_STATE_FILE": str(tmp_path / "s.json")}),
        repo=LocalJsonRepository(tmp_path / "s.json"),
        aws=aws or AwsClientFactory(),
        templates=LocalFileTemplateSource(ROOT),
        **kw,
    )
    rt.sleep = lambda s: None  # type: ignore[attr-defined]
    return rt


def call(rt: Runtime, handlers: dict, method: str, path: str, body: Any = None, query: dict | None = None):
    raw = json.dumps(body) if body is not None else None
    return dispatch(HttpRequest(method=method, path=path, body=raw, query=query or {}, request_id="r"),
                    handlers=handlers, runtime=rt)


class FakeFactory:
    """Returns pre-built fake clients by service name and records target_account flags."""

    def __init__(self, **clients: Any) -> None:
        self.clients = clients
        self.requests: list[tuple[str, str | None, bool | None]] = []

    def client(self, service: str, *, region: str | None = None, target_account: bool | None = None):
        self.requests.append((service, region, target_account))
        return self.clients[service]

    def resource(self, service: str, **kw):
        return self.clients[service]

    def region_name(self, region: str | None = None) -> str:
        return region or "us-east-1"
