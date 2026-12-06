"""Unit tests for mdr_core.errors (task 2.4; Requirements 3.8, 5.4, 5.5, 5.8, 13.1)."""

from __future__ import annotations

import json

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from mdr_core.errors import (
    CALL_ORIGIN_ATTR,
    HTTP_STATUS,
    TARGET_ACCESS_DENIED_CODES,
    CallOrigin,
    ConfigError,
    ConflictError,
    ErrorCode,
    MdrError,
    OperationDisabledError,
    RepositoryUnavailableError,
    ValidationError,
    classify_client_error,
    to_error_envelope,
)

SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"


def client_error(code: str, op: str = "DescribeStacks", message: str = "msg") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, op)


def test_every_code_has_http_status() -> None:
    assert set(HTTP_STATUS) == set(ErrorCode)
    assert HTTP_STATUS[ErrorCode.VALIDATION_FAILED] == 400
    assert HTTP_STATUS[ErrorCode.CONFLICT] == 409
    assert HTTP_STATUS[ErrorCode.AWS_CALL_FAILED] == 502
    assert HTTP_STATUS[ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED] == 403


def test_envelope_shape_for_mdr_error() -> None:
    status, body = to_error_envelope(ValidationError("缺少 deploymentId", details={"field": "deploymentId"}), "req-1")
    assert status == 400
    assert body == {
        "code": "VALIDATION_FAILED",
        "message": "缺少 deploymentId",
        "requestId": "req-1",
        "error": "缺少 deploymentId",
        "details": {"field": "deploymentId"},
    }


def test_details_whitelist_and_value_check() -> None:
    exc = MdrError("x", code=ErrorCode.AWS_CALL_FAILED,
                   details={"phase": "p2", "stackName": "mdr-foundation", "raw": "nope", "component": "bad value with spaces"})
    _, body = to_error_envelope(exc, "r")
    assert body["details"] == {"phase": "p2", "stackName": "mdr-foundation"}


def test_unknown_exception_does_not_leak() -> None:
    status, body = to_error_envelope(RuntimeError(f"Traceback (most recent call last): key={SECRET}"), "r")
    assert status == 500
    assert body["code"] == "INTERNAL_ERROR"
    dumped = json.dumps(body, ensure_ascii=False)
    assert SECRET not in dumped and "Traceback" not in dumped
    assert "details" not in body


def test_client_error_maps_to_aws_call_failed_with_code_only() -> None:
    status, body = to_error_envelope(client_error("ThrottlingException", message=f"secret {SECRET}"), "r")
    assert status == 502
    assert body["code"] == "AWS_CALL_FAILED"
    assert body["details"] == {"awsErrorCode": "ThrottlingException"}
    assert SECRET not in json.dumps(body)


def test_assume_role_failure_is_target_account_access_failed() -> None:
    err = client_error("AccessDenied", op="AssumeRole")
    setattr(err, CALL_ORIGIN_ATTR, CallOrigin(operation="sts:AssumeRole"))
    status, body = to_error_envelope(err, "r")
    assert (status, body["code"]) == (403, "TARGET_ACCOUNT_ACCESS_FAILED")


@pytest.mark.parametrize("code", sorted(TARGET_ACCESS_DENIED_CODES))
def test_target_account_denied_codes(code: str) -> None:
    err = client_error(code)
    assert classify_client_error(err, origin=CallOrigin("guardduty:ListDetectors", target_account=True)) \
        == ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED
    # Same code on a platform resource stays AWS_CALL_FAILED.
    assert classify_client_error(err, origin=CallOrigin("dynamodb:GetItem", target_account=False)) \
        == ErrorCode.AWS_CALL_FAILED


def test_assume_role_any_code() -> None:
    assert classify_client_error(client_error("Throttling"), origin=CallOrigin("sts:AssumeRole")) \
        == ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED


def test_target_account_non_denied_code_is_aws_call_failed() -> None:
    assert classify_client_error(client_error("ValidationError"), origin=CallOrigin("cfn:CreateStack", True)) \
        == ErrorCode.AWS_CALL_FAILED


def test_client_error_without_origin_treated_as_platform() -> None:
    _, body = to_error_envelope(client_error("AccessDenied"), "r")
    assert body["code"] == "AWS_CALL_FAILED"


def test_repository_unavailable_from_client_error_is_aws_call_failed() -> None:
    try:
        try:
            raise client_error("ResourceNotFoundException", op="DescribeTable")
        except ClientError as e:
            raise RepositoryUnavailableError("状态存储不可用") from e
    except RepositoryUnavailableError as exc:
        status, body = to_error_envelope(exc, "r")
    assert (status, body["code"]) == (502, "AWS_CALL_FAILED")
    assert body["details"]["awsErrorCode"] == "ResourceNotFoundException"


def test_repository_unavailable_from_connection_error_is_aws_call_failed() -> None:
    try:
        try:
            raise EndpointConnectionError(endpoint_url="https://dynamodb.us-east-1.amazonaws.com")
        except EndpointConnectionError as e:
            raise RepositoryUnavailableError() from e
    except RepositoryUnavailableError as exc:
        status, _ = to_error_envelope(exc, "r")
    assert status == 502


def test_repository_unavailable_config_is_internal_error() -> None:
    status, body = to_error_envelope(RepositoryUnavailableError("缺少 STATE_TABLE_NAME 配置"), "r")
    assert (status, body["code"]) == (500, "INTERNAL_ERROR")


def test_config_conflict_disabled() -> None:
    assert to_error_envelope(ConfigError("x"))[0] == 500
    assert to_error_envelope(ConflictError())[0] == 409
    status, body = to_error_envelope(OperationDisabledError())
    assert status == 403 and body["code"] == "OPERATION_DISABLED"
    assert body["requestId"]  # generated when absent


def test_message_is_redacted_even_if_service_put_secret_in_it() -> None:
    _, body = to_error_envelope(MdrError(f"bad {SECRET}"), "r")
    assert SECRET not in body["message"] and body["message"] == body["error"]
