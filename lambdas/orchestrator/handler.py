"""MDR Tool Orchestrator Lambda handler (Step Functions tasks).

Actions:
- ``deploy``: start a phase (``mdr_core.orchestration.steps.start_phase``)
- ``check_status``: poll a phase (``mdr_core.orchestration.steps.check_phase``)

Phase mapping: P1 ``mdr-foundation`` and P3 ``mdr-routing`` (CloudFormation),
P2 direct API calls, P4 the official ASR stack ``mdr-asr-orchestrator``. The
legacy P2/P4 CloudFormation stacks are no longer used.
State is written through the Repository (DynamoDB in Lambda).
"""

import logging

from mdr_core import logging as mdr_logging
from mdr_core.orchestration import steps
from mdr_core.runtime import get_runtime

mdr_logging.configure()
logger = logging.getLogger(__name__)


def lambda_handler(event, context):
    action = event.get("action", "")
    phase = event.get("phase", "")
    deployment_id = event.get("deploymentId", "")
    logger.info("orchestrator action=%s phase=%s", action, phase)

    if action == "deploy":
        return steps.start_phase(get_runtime(), phase, deployment_id, event.get("params") or {})
    if action == "check_status":
        return steps.check_phase(get_runtime(), phase, deployment_id, event.get("stackId", ""))
    raise ValueError(f"Unknown action: {action}")
