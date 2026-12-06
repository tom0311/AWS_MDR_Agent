"""Runtime: the dependencies every operation receives, and how they are assembled.

- ``build_runtime(settings, ...)`` creates the Repository (``get_repository``), the AWS
  client factory (``ForbiddenClientFactory`` in LOCAL_MODE) and the template source
  (local ``templates/`` outside Lambda, the templates bucket in Lambda).
- ``get_runtime()`` caches one Runtime per process for Lambda container reuse. Only a
  successfully built Runtime is cached: if building fails (e.g. the DynamoDB
  repository cannot be constructed), the next call tries again.
- ``set_runtime()`` is the test injection point.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from .config import Settings
from .repositories.base import Repository

DeployMode = Literal["direct", "step_functions"]


@dataclass
class Runtime:
    settings: Settings
    repo: Repository
    aws: Any                      # AwsClientFactory, or ForbiddenClientFactory in LOCAL_MODE
    templates: Any = None         # TemplateSource
    deploy_mode: DeployMode = "direct"
    state_machine_arn: str = ""
    now: Any = field(default=time.time)   # wall-clock seconds, injectable for tests
    background: Any = None        # callable(fn, *args) -> None; Dev_Server starts a thread


def build_runtime(settings: Settings | None = None, *, deploy_mode: DeployMode = "direct",
                  background: Any = None, state_machine_arn: str | None = None) -> Runtime:
    from .aws.client_factory import AwsClientFactory, ForbiddenClientFactory
    from .orchestration.stack_ops import LocalFileTemplateSource, S3TemplateSource
    from .repositories import get_repository

    settings = settings or Settings.from_env()
    aws = ForbiddenClientFactory() if settings.local_mode else AwsClientFactory()
    # In LOCAL_MODE the repository is always local; it never needs the AWS factory.
    repo = get_repository(settings, None if settings.local_mode else aws)
    templates = (S3TemplateSource(settings.templates_bucket) if settings.in_lambda
                 else LocalFileTemplateSource(settings.project_root))
    return Runtime(settings=settings, repo=repo, aws=aws, templates=templates, deploy_mode=deploy_mode,
                   state_machine_arn=state_machine_arn if state_machine_arn is not None
                   else os.environ.get("STATE_MACHINE_ARN", ""),
                   background=background)


_cached: Runtime | None = None
_lock = threading.Lock()


def get_runtime(**kwargs: Any) -> Runtime:
    global _cached
    with _lock:
        if _cached is None:
            _cached = build_runtime(**kwargs)  # raises without caching on failure
        return _cached


def set_runtime(runtime: Runtime | None) -> None:
    """Replace (or clear, with None) the cached Runtime. For tests and entry points."""
    global _cached
    with _lock:
        _cached = runtime
