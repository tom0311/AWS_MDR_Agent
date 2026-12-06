"""Unit tests for mdr_core.logging and finalize_tool_result (task 2.10; Requirements 13.1, 13.4)."""

from __future__ import annotations

import io
import json
import logging

import pytest

from mdr_core import logging as mdr_logging
from mdr_core.redaction import RedactingLogFilter, finalize_tool_result

ACCESS_KEY = "ASIAQWERTYUIOPASDFGH"
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"


@pytest.fixture
def root_capture():
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root.handlers = [handler]
    yield root, handler, stream
    root.handlers, root.level = saved_handlers, saved_level


@pytest.mark.parametrize("env", [{}, {"LOG_REDACTION": "off", "MDR_DISABLE_REDACTION": "1", "DEBUG": "true"},
                                 {"LOCAL_MODE": "true"}, {"AWS_LAMBDA_FUNCTION_NAME": "fn"}])
def test_configure_redacts_regardless_of_env(root_capture, monkeypatch, env) -> None:
    root, handler, stream = root_capture
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    mdr_logging.configure()
    logging.getLogger("some.child").warning("key=%s secret %s", ACCESS_KEY, SECRET, extra={"Credentials": SECRET})
    out = stream.getvalue()
    assert ACCESS_KEY not in out and SECRET not in out
    assert any(isinstance(f, RedactingLogFilter) for f in handler.filters)


def test_configure_is_idempotent(root_capture) -> None:
    _, handler, _ = root_capture
    mdr_logging.configure()
    mdr_logging.configure()
    assert sum(isinstance(f, RedactingLogFilter) for f in handler.filters) == 1


def test_configure_adds_handler_when_none(monkeypatch) -> None:
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = []
    try:
        mdr_logging.configure()
        assert root.handlers and all(any(isinstance(f, RedactingLogFilter) for f in h.filters) for h in root.handlers)
    finally:
        root.handlers = saved


def test_finalize_tool_result_redacts() -> None:
    result = {"ok": True, "Credentials": {"AccessKeyId": ACCESS_KEY}, "note": f"used {SECRET}"}
    out = finalize_tool_result(result)
    dumped = json.dumps(out)
    assert ACCESS_KEY not in dumped and SECRET not in dumped and out["ok"] is True
