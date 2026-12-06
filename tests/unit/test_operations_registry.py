"""Operation registry and runtime assembly (task 7.7; Requirements 2.1–2.3, 3.8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mdr_core import runtime as runtime_mod
from mdr_core.aws.client_factory import AwsClientFactory, ForbiddenClientFactory
from mdr_core.config import Settings
from mdr_core.contract.api_contract import OPERATION_NAMES
from mdr_core.errors import RepositoryUnavailableError
from mdr_core.orchestration.stack_ops import LocalFileTemplateSource, S3TemplateSource
from mdr_core.repositories.dynamodb import DynamoDBRepository
from mdr_core.repositories.local_json import LocalJsonRepository
from mdr_core.services import OPERATIONS, SERVICE_TABLE, service_handler


def test_registry_matches_contract_exactly() -> None:
    assert set(OPERATIONS) == set(OPERATION_NAMES)
    assert set(SERVICE_TABLE) == set(OPERATION_NAMES)


@pytest.mark.parametrize("operation", sorted(OPERATION_NAMES))
def test_every_service_handler_resolves(operation) -> None:
    assert callable(service_handler(operation))


def test_build_runtime_local(tmp_path: Path) -> None:
    rt = runtime_mod.build_runtime(Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")}))
    assert isinstance(rt.repo, LocalJsonRepository) and isinstance(rt.aws, ForbiddenClientFactory)
    assert isinstance(rt.templates, LocalFileTemplateSource) and rt.deploy_mode == "direct"


def test_build_runtime_lambda() -> None:
    rt = runtime_mod.build_runtime(Settings.from_env({
        "AWS_LAMBDA_FUNCTION_NAME": "fn", "LOCAL_MODE": "false", "STATE_BACKEND": "dynamodb",
        "STATE_TABLE_NAME": "MDR-DeploymentState", "TEMPLATES_BUCKET": "tpl"}), deploy_mode="step_functions",
        state_machine_arn="arn:sm")
    assert isinstance(rt.repo, DynamoDBRepository) and isinstance(rt.aws, AwsClientFactory)
    assert isinstance(rt.templates, S3TemplateSource) and rt.templates.bucket == "tpl"
    assert rt.state_machine_arn == "arn:sm"


def test_get_runtime_does_not_cache_failures(monkeypatch, tmp_path) -> None:
    runtime_mod.set_runtime(None)
    attempts = []
    real = runtime_mod.build_runtime

    def flaky(**kw):
        attempts.append(1)
        if len(attempts) == 1:
            raise RepositoryUnavailableError("down")
        return real(Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")}))

    monkeypatch.setattr(runtime_mod, "build_runtime", flaky)
    try:
        with pytest.raises(RepositoryUnavailableError):
            runtime_mod.get_runtime()
        first = runtime_mod.get_runtime()
        assert runtime_mod.get_runtime() is first and len(attempts) == 2
    finally:
        runtime_mod.set_runtime(None)


def test_local_mode_dispatches_to_simulator(tmp_path) -> None:
    from mdr_core.http.router import HttpRequest, dispatch

    rt = runtime_mod.build_runtime(Settings.from_env({"MDR_STATE_FILE": str(tmp_path / "s.json")}))
    resp = dispatch(HttpRequest(method="GET", path="/check/p2"), handlers=OPERATIONS, runtime=rt)
    assert resp.status == 200 and resp.body["guardduty"]["detail"] == "LOCAL_MODE"
    assert rt.aws.calls == []
