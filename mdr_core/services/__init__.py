"""Operation registry (Requirements 2.1–2.3).

``OPERATIONS`` maps every ``Route.operation`` in ``API_CONTRACT`` to a handler
``(OperationRequest, Runtime) -> dict | (status, dict)``. In LOCAL_MODE the handler
delegates to ``mdr_core.local_mode.simulator``; otherwise to the AWS service. Service
modules are imported on first use so importing this package stays cheap and never
touches AWS.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any

# operation -> (service module, function name)
SERVICE_TABLE: dict[str, tuple[str, str]] = {
    "initialize_auth": ("auth", "initialize_auth"),
    "verify_connection": ("auth", "verify_connection"),
    "deploy_optional_item": ("optional", "deploy_optional_item"),
    "deploy_phase": ("deploy", "deploy_phase"),
    "get_status_all": ("status", "get_status_all"),
    "get_status": ("status", "get_status"),
    "check_p1": ("checks", "check_p1"),
    "check_p2": ("checks", "check_p2"),
    "check_p3": ("checks", "check_p3"),
    "get_compliance_scores": ("compliance", "get_compliance_scores"),
    "run_health_checks": ("compliance", "run_health_checks"),
    "list_findings": ("compliance", "list_findings"),
    "get_remediation_history": ("compliance", "get_remediation_history"),
    "generate_report": ("compliance", "generate_report"),
    "subscribe_email": ("sns", "subscribe_email"),
    "send_test_notification": ("sns", "send_test_notification"),
    "cleanup_preflight": ("cleanup", "cleanup_preflight"),
    "start_cleanup": ("cleanup", "start_cleanup"),
    "cleanup_status": ("cleanup", "cleanup_status"),
    "retry_cleanup": ("cleanup", "retry_cleanup"),
    "create_approval": ("approvals", "create_approval"),
    "get_approval": ("approvals", "get_approval"),
    "approve_approval": ("approvals", "approve_approval"),
    "reject_approval": ("approvals", "reject_approval"),
}


def service_handler(operation: str) -> Callable[..., Any]:
    module, name = SERVICE_TABLE[operation]
    return getattr(importlib.import_module(f"{__name__}.{module}"), name)


def _make(operation: str) -> Callable[..., Any]:
    def handler(op, rt):
        if rt.settings.local_mode:
            from ..local_mode import simulator

            return simulator.OPERATIONS[operation](op, rt)
        return service_handler(operation)(op, rt)

    handler.__name__ = operation
    return handler


OPERATIONS: dict[str, Callable[..., Any]] = {name: _make(name) for name in SERVICE_TABLE}
