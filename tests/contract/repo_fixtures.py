"""Repository factories shared by contract and property tests."""

from __future__ import annotations

import contextlib
import os
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

TABLE = "MDR-DeploymentState"


class SeqClock:
    """Deterministic clock; two instances started together produce identical sequences."""

    def __init__(self, start: int = 1_700_000_000) -> None:
        self.t = start

    def now_iso(self) -> str:
        from datetime import datetime, timezone

        self.t += 1
        return datetime.fromtimestamp(self.t, tz=timezone.utc).isoformat()


@contextlib.contextmanager
def aws_env() -> Iterator[None]:
    keys = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing",
            "AWS_SECRET_ACCESS_KEY": "testing", "AWS_SESSION_TOKEN": "testing"}
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def create_table(name: str = TABLE) -> None:
    import boto3

    boto3.client("dynamodb").create_table(
        TableName=name,
        KeySchema=[{"AttributeName": "deploymentId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "deploymentId", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )


@contextlib.contextmanager
def local_repo(clock=None) -> Iterator:
    from mdr_core.repositories.local_json import LocalJsonRepository

    with tempfile.TemporaryDirectory() as d:
        yield LocalJsonRepository(Path(d) / "state.json", clock=clock or SeqClock())


@contextlib.contextmanager
def dynamodb_repo(clock=None) -> Iterator:
    """A DynamoDB repository on a fresh moto table (caller need not be inside mock_aws)."""
    from moto import mock_aws

    from mdr_core.aws.client_factory import AwsClientFactory
    from mdr_core.repositories.dynamodb import DynamoDBRepository

    with aws_env(), mock_aws():
        name = f"{TABLE}-{uuid.uuid4().hex[:8]}"
        create_table(name)
        yield DynamoDBRepository(name, AwsClientFactory(), clock=clock or SeqClock())
