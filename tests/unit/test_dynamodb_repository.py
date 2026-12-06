"""Unit tests for DynamoDBRepository (task 3.3; Requirements 3.1, 3.3, 3.5, 3.8)."""

from __future__ import annotations

from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.errors import RepositoryUnavailableError, to_error_envelope
from mdr_core.repositories.dynamodb import DynamoDBRepository

DEP = "deploy-123456789012-us-east-1"
TABLE = "MDR-DeploymentState"


def make_table(name: str = TABLE) -> None:
    boto3.client("dynamodb").create_table(
        TableName=name,
        KeySchema=[{"AttributeName": "deploymentId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "deploymentId", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture
def repo(moto_aws, fake_clock) -> DynamoDBRepository:
    make_table()
    return DynamoDBRepository(TABLE, AwsClientFactory(), clock=fake_clock)


def test_missing_table_name_raises() -> None:
    with pytest.raises(RepositoryUnavailableError):
        DynamoDBRepository("", AwsClientFactory())


def test_construction_makes_no_aws_call() -> None:
    aws = MagicMock()
    DynamoDBRepository(TABLE, aws)
    aws.resource.assert_not_called()


def test_missing_table_raises_unavailable(moto_aws) -> None:
    repo = DynamoDBRepository("does-not-exist", AwsClientFactory())
    with pytest.raises(RepositoryUnavailableError) as info:
        repo.get_deployment(DEP)
    assert isinstance(info.value.__cause__, ClientError)
    status, body = to_error_envelope(info.value)
    assert status == 502 and body["code"] == "AWS_CALL_FAILED"
    assert body["details"]["awsErrorCode"] == "ResourceNotFoundException"


def test_update_phase_when_phases_missing(repo: DynamoDBRepository) -> None:
    # Record without a phases map: the old Orchestrator SET phases.#phase failed here.
    boto3.resource("dynamodb").Table(TABLE).put_item(Item={"deploymentId": DEP, "status": "authorizing"})
    repo.update_phase(DEP, "p2", "running")
    assert repo.list_phase_statuses(DEP) == {"p2": "running"}
    repo.update_phase(DEP, "p2", "done")
    repo.update_phase(DEP, "p3", "running")
    assert repo.list_phase_statuses(DEP) == {"p2": "done", "p3": "running"}
    assert repo.get_deployment(DEP)["status"] == "authorizing"


def test_update_phase_creates_record(repo: DynamoDBRepository) -> None:
    repo.update_phase(DEP, "p1", "running")
    rec = repo.get_deployment(DEP)
    assert rec["phases"] == {"p1": "running"} and rec["createdAt"] and rec["updatedAt"]


def test_update_status_missing_is_noop(repo: DynamoDBRepository) -> None:
    repo.update_status(DEP, "connected")
    assert repo.get_deployment(DEP) is None


def test_create_and_put_preserve_created_at(repo: DynamoDBRepository) -> None:
    created = repo.create_deployment({"deploymentId": DEP, "externalId": "e1"})
    again = repo.create_deployment({"deploymentId": DEP, "externalId": "e2"})
    assert again["externalId"] == "e1" and again["createdAt"] == created["createdAt"]
    repo.put_deployment({"deploymentId": DEP, "externalId": "e3"})
    rec = repo.get_deployment(DEP)
    assert rec["externalId"] == "e3" and rec["createdAt"] == created["createdAt"]


def test_cleanup_job_roundtrip_and_reserved_filtering(repo: DynamoDBRepository) -> None:
    repo.put_cleanup_job({"inProgress": True, "done": False, "startTime": 1700000000.5,
                          "results": [{"stack": "mdr-routing", "status": "waiting"}]})
    job = repo.get_cleanup_job()
    assert job == {"jobId": "cleanup", "inProgress": True, "done": False, "startTime": 1700000000.5,
                   "results": [{"stack": "mdr-routing", "status": "waiting"}]}
    assert repo.get_latest_deployment() is None
    assert repo.get_deployment("_job#cleanup") is None


def test_latest_and_clear(repo: DynamoDBRepository) -> None:
    repo.update_phase("deploy-111111111111-us-east-1", "p1", "done")
    repo.update_phase("deploy-222222222222-us-east-1", "p1", "done")
    repo.put_cleanup_job({"done": True})
    assert repo.get_latest_deployment()["deploymentId"] == "deploy-222222222222-us-east-1"
    repo.clear_deployments()
    assert repo.get_latest_deployment() is None
    assert repo.get_cleanup_job()["done"] is True


def _stub_repo(error: Exception) -> DynamoDBRepository:
    table = MagicMock()
    for name in ("get_item", "put_item", "update_item", "scan"):
        getattr(table, name).side_effect = error
    aws = MagicMock()
    aws.resource.return_value.Table.return_value = table
    return DynamoDBRepository(TABLE, aws)


@pytest.mark.parametrize("error", [
    ClientError({"Error": {"Code": "AccessDeniedException", "Message": "x"}}, "GetItem"),
    ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "UpdateItem"),
    EndpointConnectionError(endpoint_url="https://dynamodb.us-east-1.amazonaws.com"),
])
@pytest.mark.parametrize("op", [
    lambda r: r.get_deployment(DEP), lambda r: r.put_deployment({"deploymentId": DEP}),
    lambda r: r.update_phase(DEP, "p1", "done"), lambda r: r.update_status(DEP, "x"),
    lambda r: r.get_latest_deployment(), lambda r: r.put_cleanup_job({}), lambda r: r.get_cleanup_job(),
])
def test_aws_failures_raise_unavailable(error, op) -> None:
    with pytest.raises(RepositoryUnavailableError) as info:
        op(_stub_repo(error))
    assert info.value.__cause__ is error
    assert to_error_envelope(info.value)[0] == 502


def test_resource_creation_failure_raises_unavailable() -> None:
    aws = MagicMock()
    aws.resource.side_effect = EndpointConnectionError(endpoint_url="x")
    with pytest.raises(RepositoryUnavailableError):
        DynamoDBRepository(TABLE, aws).get_deployment(DEP)
