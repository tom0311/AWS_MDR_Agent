"""Helpers for tool tests."""

from __future__ import annotations

import io
import json
import logging
from contextlib import contextmanager
from pathlib import Path

from mdr_core.context import RequestContext
from tests.unit.svc_helpers import FakeFactory, make_runtime
from tools.approvals import AllowAllApprovalVerifier, DenyAllApprovalVerifier
from tools.identity import StaticIdentityResolver, UnverifiedIdentityResolver
from tools.runtime import invoke_tool
from tools.settings import ToolSettings

ACCOUNT = "123456789012"
DEP = f"deploy-{ACCOUNT}-us-east-1"
KEY = "3f2b6c1e-9a4d-4c2b-8f1e-0a1b2c3d4e5f"
SETTINGS = ToolSettings(account_id=ACCOUNT, allowed_regions=("us-east-1", "eu-west-1"))
CHG = {"deploymentId": DEP, "idempotencyKey": KEY, "approvalId": "appr-12345678"}
DST = {**CHG, "confirmApprovalId": "appr-87654321"}
OPERATOR = StaticIdentityResolver("user-1:MdrOperator")


def tool_runtime(tmp_path: Path, **clients):
    return make_runtime(tmp_path, aws=FakeFactory(**clients))


def call(name, args, rt, *, identity=OPERATOR, approvals=None, ctx=None, settings=SETTINGS, target=None):
    return invoke_tool(name, args, ctx=ctx or RequestContext(requestId="req-1", sessionId="sess-1"), rt=rt,
                       settings=settings, identity_resolver=identity,
                       approvals=approvals or DenyAllApprovalVerifier(), target=target)


ALLOW = AllowAllApprovalVerifier()
UNVERIFIED = UnverifiedIdentityResolver()


@contextmanager
def captured_audit():
    logger = logging.getLogger("mdr.audit")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    saved = logger.handlers[:], logger.level, logger.propagate
    logger.handlers, logger.propagate = [handler], False
    logger.setLevel(logging.INFO)
    records: list[dict] = []
    try:
        yield records
    finally:
        records.extend(json.loads(line) for line in stream.getvalue().splitlines() if line.strip())
        logger.handlers, logger.level, logger.propagate = saved[0], saved[1], saved[2]
