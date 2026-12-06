"""CloudFormation stack decisions and template sources (Requirements 2.5, 14.3).

- ``decide_stack_action`` is the single decision table used by P1, P3 and P4.
- ``build_cfn_params`` maps frontend parameters to CFN parameters for P1/P3 only.
  P2 is direct API calls and P4 uses fixed official-ASR parameters; their legacy
  legacy CloudFormation stacks for those phases are deprecated.
- ``TemplateSource`` hides where a phase template comes from: the local
  ``templates/`` directory (Dev_Server) or the templates bucket (Lambda).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from ..redaction import redact_text

StackAction = Literal["skip", "wait", "recreate", "create"]

ASR_STACK_NAME = "mdr-asr-orchestrator"
ASR_TEMPLATE_URL = ("https://solutions-reference.s3.amazonaws.com/"
                    "automated-security-response-on-aws/latest/aws-sharr-deploy.template")
ASR_PARAMETERS = (
    {"ParameterKey": "LoadSCAdminStack", "ParameterValue": "yes"},
    {"ParameterKey": "TicketGenFunctionName", "ParameterValue": ""},
    {"ParameterKey": "ReuseOrchestratorLogGroup", "ParameterValue": "no"},
    {"ParameterKey": "UseCloudWatchMetrics", "ParameterValue": "no"},
    {"ParameterKey": "UseCloudWatchMetricsAlarms", "ParameterValue": "no"},
)
ASR_CAPABILITIES = ("CAPABILITY_NAMED_IAM", "CAPABILITY_AUTO_EXPAND")


@dataclass(frozen=True)
class PhaseStack:
    stack_name: str
    template_key: str


# CFN-deployed phases. P2 (direct API) and P4 (official ASR URL) are not here.
PHASE_STACKS: dict[str, PhaseStack] = {
    "p1": PhaseStack("mdr-foundation", "templates/phase1-foundation.yaml"),
    "p3": PhaseStack("mdr-routing", "templates/phase3-routing.yaml"),
}

# frontend param -> CFN parameter, per phase. Parameters not listed are dropped
# (the legacy code passed unknown keys through verbatim).
PHASE_PARAM_MAP: dict[str, dict[str, str]] = {
    "p1": {"email": "NotificationEmail"},
    "p3": {"email": "NotificationEmail"},
}

COMPLETE = ("CREATE_COMPLETE", "UPDATE_COMPLETE")
RECREATE = ("ROLLBACK_COMPLETE", "DELETE_COMPLETE")


def decide_stack_action(existing_status: str | None) -> StackAction:
    if existing_status in COMPLETE:
        return "skip"
    if existing_status and existing_status.endswith("_IN_PROGRESS"):
        return "wait"
    if existing_status in RECREATE:
        return "recreate"
    return "create"


def build_cfn_params(phase: str, params: dict | None) -> list[dict]:
    mapping = PHASE_PARAM_MAP.get(phase, {})
    return [{"ParameterKey": mapping[k], "ParameterValue": str(v)}
            for k, v in (params or {}).items() if k in mapping]


def stack_tags(phase: str, deployment_id: str, extra: dict | None = None) -> list[dict]:
    tags = [{"Key": "Project", "Value": "MDR-Deploy-Wizard"}, {"Key": "Phase", "Value": phase},
            {"Key": "DeploymentId", "Value": deployment_id}]
    tags += [{"Key": k, "Value": v} for k, v in (extra or {}).items()]
    return tags


class TemplateSource(Protocol):
    def template_args(self, phase: str) -> dict:
        """``{"TemplateBody": ...}`` or ``{"TemplateURL": ...}`` for ``create_stack``."""


class LocalFileTemplateSource:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def template_args(self, phase: str) -> dict:
        stack = PHASE_STACKS[phase]
        return {"TemplateBody": (self.root / stack.template_key).read_text(encoding="utf-8")}


class S3TemplateSource:
    def __init__(self, bucket: str) -> None:
        self.bucket = bucket

    def template_args(self, phase: str) -> dict:
        stack = PHASE_STACKS[phase]
        return {"TemplateURL": f"https://{self.bucket}.s3.amazonaws.com/{stack.template_key}"}


def get_stack_status(cfn, stack_name: str) -> dict | None:
    """``{stackId, status, reason}`` or None if the stack does not exist."""
    from botocore.exceptions import ClientError

    try:
        stacks = cfn.describe_stacks(StackName=stack_name).get("Stacks", [])
    except ClientError as exc:
        if "does not exist" in str(exc):
            return None
        raise
    if not stacks:
        return None
    s = stacks[0]
    return {"stackId": s.get("StackId", ""), "status": s.get("StackStatus", ""),
            "reason": redact_text(s.get("StackStatusReason", "") or "")}


def failure_reason(cfn, stack_name: str, limit: int = 50) -> str:
    """First failed resource reason from recent stack events, redacted; '' if none."""
    try:
        events = cfn.describe_stack_events(StackName=stack_name).get("StackEvents", [])[:limit]
    except Exception:  # noqa: BLE001 - diagnostics only
        return ""
    for ev in reversed(events):
        if str(ev.get("ResourceStatus", "")).endswith("_FAILED") and ev.get("ResourceStatusReason"):
            return redact_text(f"{ev.get('LogicalResourceId', '')}: {ev['ResourceStatusReason']}")[:300]
    return ""


def wait_for(cfn, waiter_name: str, stack_name: str, *, delay: int, max_attempts: int) -> None:
    cfn.get_waiter(waiter_name).wait(StackName=stack_name,
                                     WaiterConfig={"Delay": delay, "MaxAttempts": max_attempts})
