"""Unit tests for mdr_core.redaction (task 2.2; Requirements 13.1, 13.2)."""

from __future__ import annotations

import io
import json
import logging

import pytest

from mdr_core.redaction import REDACTED, RedactingLogFilter, is_sensitive_key, redact, redact_text

ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"
TEMP_KEY = "ASIAQWERTYUIOPASDFGH"
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
SESSION = "IQoJb3JpZ2luX2VjEJr" + "A" * 200 + "Zm9v=="
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXZhbHVlLWhlcmU"


@pytest.mark.parametrize(
    "key",
    ["AccessKeyId", "SecretAccessKey", "SessionToken", "aws_access_key_id", "AWS_SECRET_ACCESS_KEY",
     "aws-session-token", "Authorization", "idToken", "AccessToken", "refresh_token", "Credentials", "JWT"],
)
def test_sensitive_keys_case_and_separator_insensitive(key: str) -> None:
    assert is_sensitive_key(key)
    assert redact({key: "anything"}) == {key: REDACTED}


@pytest.mark.parametrize("value", [ACCESS_KEY, TEMP_KEY, SECRET, SESSION, JWT])
def test_credential_values_removed_from_strings(value: str) -> None:
    text = f"error calling sts with {value} in message"
    out = redact_text(text)
    assert value not in out
    assert REDACTED in out
    assert out.startswith("error calling sts with ")


def test_labelled_secret_and_bearer() -> None:
    out = redact_text('secret="hunter2hunter2" token: abcdefgh12345 Authorization: Bearer abc.def-ghi')
    assert "hunter2hunter2" not in out
    assert "abcdefgh12345" not in out
    assert "abc.def-ghi" not in out


def test_nested_structures_and_non_sensitive_preserved() -> None:
    data = {
        "deploymentId": "deploy-123456789012-us-east-1",
        "Credentials": {"AccessKeyId": ACCESS_KEY, "SecretAccessKey": SECRET, "SessionToken": SESSION},
        "items": [{"note": f"key {ACCESS_KEY}"}, ("tuple", JWT), 42, None, True],
        "arn": "arn:aws:iam::123456789012:role/MDR-CrossAccount-Role",
    }
    out = redact(data)
    dumped = json.dumps(out, default=str)
    for v in (ACCESS_KEY, SECRET, SESSION, JWT):
        assert v not in dumped
    assert out["deploymentId"] == data["deploymentId"]
    assert out["arn"] == data["arn"]
    assert out["Credentials"] == REDACTED
    assert out["items"][2:] == [42, None, True]
    assert isinstance(out["items"][1], tuple)


def test_redact_is_idempotent_and_does_not_mutate_input() -> None:
    data = {"a": [f"{ACCESS_KEY} {SECRET}"], "token": "x"}
    original = json.dumps(data)
    once = redact(data)
    assert redact(once) == once
    assert json.dumps(data) == original


def test_ordinary_values_untouched() -> None:
    for s in ["mdr-foundation", "CREATE_COMPLETE", "us-east-1", "0123456789abcdef0123456789abcdef01234567",
              "https://solutions-reference.s3.amazonaws.com/x/latest/aws-sharr-deploy.template", "已存在，已跳过"]:
        assert redact_text(s) == s


def _capture(logger_name: str) -> tuple[logging.Logger, io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s|%(extra_field)s"))
    handler.addFilter(RedactingLogFilter())
    logger = logging.getLogger(logger_name)
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    return logger, stream


def test_log_filter_redacts_msg_args_and_extra() -> None:
    logger, stream = _capture("test.redaction.filter")
    logger.info("creds %s and %s", ACCESS_KEY, {"SecretAccessKey": SECRET}, extra={"extra_field": f"jwt={JWT}"})
    out = stream.getvalue()
    for v in (ACCESS_KEY, SECRET, JWT):
        assert v not in out
    assert out.startswith("creds ")


def test_log_filter_redacts_exception_text() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RedactingLogFilter())
    logger = logging.getLogger("test.redaction.exc")
    logger.handlers = [handler]
    logger.propagate = False
    try:
        raise RuntimeError(f"boom {SECRET}")
    except RuntimeError:
        logger.exception("failed")
    out = stream.getvalue()
    assert SECRET not in out
    assert "RuntimeError" in out
