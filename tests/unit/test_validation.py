"""Unit tests for mdr_core.contract.validation (task 4.1; Requirements 5.1, 5.6)."""

from __future__ import annotations

import pytest

from mdr_core.contract.validation import check_schema, first_error, is_valid

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["deploymentId"],
    "properties": {
        "deploymentId": {"type": "string", "pattern": r"^deploy-\d{12}-[a-z]{2}(-gov)?-[a-z]+-\d$"},
        "count": {"type": "integer"},
        "flag": {"type": "boolean"},
        "mode": {"type": "string", "enum": ["auto", "manual"]},
        "email": {"type": "string", "format": "email", "maxLength": 254},
        "name": {"type": "string", "minLength": 2, "maxLength": 5},
        "tags": {"type": "array", "maxItems": 2, "items": {"type": "string", "maxLength": 3}},
        "maybe": {"type": ["string", "null"]},
        "params": {"type": "object", "additionalProperties": False,
                   "properties": {"x": {"type": "string"}}},
    },
}
OK = {"deploymentId": "deploy-123456789012-us-east-1"}


def test_valid() -> None:
    assert first_error({**OK, "count": 3, "flag": True, "mode": "auto", "email": "a.b@example.com", "name": "abc",
                        "tags": ["a", "bc"], "maybe": None, "params": {"x": "y"}}, SCHEMA) is None
    assert is_valid({"deploymentId": "deploy-123456789012-us-gov-west-1"}, SCHEMA)


@pytest.mark.parametrize("instance,path", [
    ([], "body"),
    ({}, "body.deploymentId"),
    ({**OK, "extra": 1}, "body.extra"),
    ({"deploymentId": "deploy-1-us-east-1"}, "body.deploymentId"),
    ({"deploymentId": "arn:aws:iam::123456789012:role/x"}, "body.deploymentId"),
    ({**OK, "count": "3"}, "body.count"),
    ({**OK, "count": True}, "body.count"),
    ({**OK, "flag": 1}, "body.flag"),
    ({**OK, "mode": "AUTO"}, "body.mode"),
    ({**OK, "email": "not-an-email"}, "body.email"),
    ({**OK, "email": "a@" + "b" * 260 + ".com"}, "body.email"),
    ({**OK, "name": "a"}, "body.name"),
    ({**OK, "name": "abcdef"}, "body.name"),
    ({**OK, "tags": ["a", "b", "c"]}, "body.tags"),
    ({**OK, "tags": ["abcd"]}, "body.tags[0]"),
    ({**OK, "maybe": 3}, "body.maybe"),
    ({**OK, "params": {"x": "y", "boto3_action": "DeleteStack"}}, "body.params.boto3_action"),
])
def test_first_error_path(instance, path) -> None:
    err = first_error(instance, SCHEMA)
    assert err is not None and err[0] == path


def test_check_schema_rejects_unknown_keywords() -> None:
    check_schema(SCHEMA)
    with pytest.raises(ValueError):
        check_schema({"type": "object", "minProperties": 1})
    with pytest.raises(ValueError):
        check_schema({"type": "string", "format": "uri"})
    with pytest.raises(ValueError):
        check_schema({"type": "object", "properties": {"a": {"oneOf": []}}})
