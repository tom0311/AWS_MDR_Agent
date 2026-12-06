"""Shared MDR business core.

Single implementation of checks, deployments, notifications, cleanup, compliance,
reports and state access, used by the local dev server, the Lambda handlers and
(later) the AgentCore Gateway tool Lambdas.

Runtime dependencies: Python standard library plus boto3/botocore (bundled in Lambda).
No module creates AWS clients at import time.
"""

__version__ = "0.1.0"
