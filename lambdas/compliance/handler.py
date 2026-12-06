"""MDR Tool Compliance Lambda handler (Phase 5 operations).

Two entry shapes:
- API Gateway proxy events (``httpMethod`` present) for ``/compliance``, ``/health``,
  ``/findings``, ``/remediation-history`` and ``/report`` go through
  ``mdr_core.http.router.dispatch``. The legacy handler only understood ``action``
  events and raised ``ValueError`` for these.
- ``{"action": ...}`` events (direct invocation) keep the legacy actions:
  ``get_compliance``, ``health_check``, ``generate_report``, ``get_findings``.
"""

import logging
from types import SimpleNamespace

from mdr_core import logging as mdr_logging
from mdr_core.http.apigw import handle_proxy_event, is_proxy_event
from mdr_core.runtime import get_runtime
from mdr_core.services import OPERATIONS
from mdr_core.services import compliance

mdr_logging.configure()
logger = logging.getLogger(__name__)

ACTIONS = {
    "get_compliance": lambda op, rt: compliance.get_compliance_scores(op, rt),
    "health_check": lambda op, rt: compliance.run_health_checks(op, rt),
    "generate_report": lambda op, rt: compliance.generate_report(op, rt),
    "get_findings": lambda op, rt: compliance.list_findings(op, rt, max_results=int(op.body.get("maxResults", 50))),
}


def handle_action(event: dict) -> dict:
    action = event.get("action", "")
    fn = ACTIONS.get(action)
    if fn is None:
        raise ValueError(f"Unknown action: {action}")
    body = {k: v for k, v in event.items() if k != "action"}
    op = SimpleNamespace(body=body, query={}, path_params={}, headers={})
    return fn(op, get_runtime())


def lambda_handler(event, context):
    if is_proxy_event(event):
        logger.info("request %s %s", event.get("httpMethod", ""), event.get("path", ""))
        return handle_proxy_event(event, handlers=OPERATIONS, get_runtime=get_runtime)
    logger.info("action %s", event.get("action", ""))
    return handle_action(event)
