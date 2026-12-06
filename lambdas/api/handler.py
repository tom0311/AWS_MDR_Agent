"""MDR Tool API Lambda handler: an API Gateway proxy adapter over ``mdr_core``.

All routing, validation and business logic live in ``mdr_core``; this module only
hands the proxy event to ``mdr_core.http.apigw``. Deployments are started through the
Step Functions state machine (``deploy_mode="step_functions"``). State is always
DynamoDB in Lambda; a missing or failing table yields an Error_Envelope, never a
local-file fallback.
"""

import logging

from mdr_core import logging as mdr_logging
from mdr_core.http.apigw import handle_proxy_event
from mdr_core.runtime import get_runtime
from mdr_core.services import OPERATIONS

mdr_logging.configure()
logger = logging.getLogger(__name__)

DEPLOY_MODE = "step_functions"


def lambda_handler(event, context):
    logger.info("request %s %s", event.get("httpMethod", ""), event.get("path", ""))
    return handle_proxy_event(event, handlers=OPERATIONS, get_runtime=lambda: get_runtime(deploy_mode=DEPLOY_MODE))
