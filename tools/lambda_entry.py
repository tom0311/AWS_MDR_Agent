"""Shared entry logic for the three tool Lambdas (Requirements 8.6, 13.4).

Each Lambda serves exactly one Gateway Target. A tool that belongs to another Target is
refused, so a misconfigured Target cannot run a destructive tool with the read role.
Deployments started from tools go through Step Functions (the P4 stack outlives a
Lambda invocation).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from mdr_core import logging as mdr_logging
from mdr_core.aws.assume_role import target_account_factory
from mdr_core.errors import to_error_envelope
from mdr_core.redaction import finalize_tool_result
from mdr_core.runtime import get_runtime

from .approvals import verifier_from_settings
from .context import from_lambda
from .identity import resolver_from_settings
from .runtime import invoke_tool
from .settings import ToolSettings

logger = logging.getLogger("mdr.tools")


def make_handler(target: str):
    mdr_logging.configure()

    def lambda_handler(event: Any, context: Any) -> dict:
        settings = ToolSettings.from_env()
        try:
            if settings.target != target:
                raise RuntimeError(f"MDR_TOOL_TARGET={settings.target!r} does not match handler {target!r}")
            call = from_lambda(event, context, expected_target=target)
            base = get_runtime(deploy_mode="step_functions")
        except Exception as exc:  # noqa: BLE001 - refuse with an envelope, never run the tool
            _, envelope = to_error_envelope(exc)
            return {"ok": False, "error": finalize_tool_result(envelope)}
        deployment_id = call.ctx.deploymentId
        rt = base
        if deployment_id and settings.credential_mode == "assume_role":
            rt = replace(base, aws=target_account_factory("assume_role", deployment_id, base.repo, base.aws))
        return invoke_tool(call.tool, event, ctx=call.ctx, rt=rt, settings=settings,
                           identity_resolver=resolver_from_settings(settings),
                           approvals=verifier_from_settings(settings), headers=call.headers, target=target)

    return lambda_handler
