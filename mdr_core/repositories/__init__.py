"""Repository assembly (Requirements 3.4, 3.7, 3.8).

``get_repository(settings, aws)`` returns the backend chosen by ``select_backend``.
In the Lambda configuration (``AWS_LAMBDA_FUNCTION_NAME`` set, ``STATE_BACKEND=dynamodb``,
``LOCAL_MODE=false``) only ``DynamoDBRepository`` is constructed: ``local_json`` is not
imported and ``MDR_STATE_FILE`` is not read. Construction failures propagate as
``RepositoryUnavailableError``; there is no local fallback.
"""

from __future__ import annotations

from typing import Any

from .base import CleanupJob, Clock, DeploymentRecord, Repository, SystemClock

__all__ = ["CleanupJob", "Clock", "DeploymentRecord", "Repository", "SystemClock", "get_repository"]


def get_repository(settings: Any, aws: Any = None, clock: Clock | None = None) -> Repository:
    if settings.state_backend == "dynamodb":
        from .dynamodb import DynamoDBRepository

        if aws is None:
            from ..aws.client_factory import AwsClientFactory

            aws = AwsClientFactory()
        return DynamoDBRepository(settings.state_table_name, aws, clock=clock)

    from .local_json import LocalJsonRepository

    return LocalJsonRepository(settings.state_file, clock=clock)
