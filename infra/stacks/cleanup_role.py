"""CloudFormation service role for deleting the MDR stacks (Phase 5, user-approved scope).

Without a service role, ``DeleteStack`` deletes the stack's resources with the caller's
credentials, and the destructive tool role has no CloudTrail/Config/IAM/SNS/EventBridge delete
permissions, so the stacks end in ``DELETE_FAILED``. This role is passed with ``RoleARN`` only
for ``ROLE_STACKS``; ``mdr-asr-orchestrator`` (official ASR, many resource types) is not covered
and is reported in ``remaining`` with manual steps when it cannot be deleted.

Every statement is limited to the resource names defined in ``templates/phase1-foundation.yaml``,
``templates/phase3-routing.yaml`` and ``templates/trust-role.yaml``. Exception: AWS Config
recorder / delivery channel APIs do not support resource-level permissions, so those use ``*``.
The role trusts only ``cloudformation.amazonaws.com``; the destructive tool role may pass it
only to CloudFormation.
"""

from __future__ import annotations

from aws_cdk import Stack
from aws_cdk import aws_iam as iam
from constructs import Construct

ROLE_NAME = "MDR-CleanupExecutionRole"
ROLE_STACKS = ("mdr-foundation", "mdr-routing", "MDR-CrossAccount-Role")

TRAIL = "mdr-audit-trail"
BUCKET_PREFIXES = ("mdr-cloudtrail", "mdr-config")
IAM_ROLES = ("mdr-config-role", "mdr-flow-logs-role", "MDR-CrossAccount-Role")
LOG_GROUP = "/mdr/vpc-flow-logs"
BUDGET = "MDR-Monthly-Cost-Alert"
TOPIC = "mdr-security-alerts"
RULE_PREFIX = "mdr-"


class CleanupExecutionRole(Construct):
    def __init__(self, scope: Construct, construct_id: str) -> None:
        super().__init__(scope, construct_id)
        stack = Stack.of(self)
        p, r, a = stack.partition, stack.region, stack.account

        def allow(actions: list[str], resources: list[str]) -> iam.PolicyStatement:
            return iam.PolicyStatement(actions=actions, resources=resources)

        buckets = [f"arn:{p}:s3:::{prefix}-{a}-{r}" for prefix in BUCKET_PREFIXES]
        topic = f"arn:{p}:sns:{r}:{a}:{TOPIC}"
        statements = [
            allow(["cloudtrail:StopLogging", "cloudtrail:DeleteTrail", "cloudtrail:GetTrail",
                   "cloudtrail:GetTrailStatus", "cloudtrail:ListTags", "cloudtrail:RemoveTags"],
                  [f"arn:{p}:cloudtrail:{r}:{a}:trail/{TRAIL}"]),
            allow(["cloudtrail:DescribeTrails"], ["*"]),  # read-only, no resource-level support
            allow(["s3:DeleteBucket", "s3:DeleteBucketPolicy", "s3:GetBucketPolicy", "s3:GetBucketLocation",
                   "s3:ListBucket"], buckets),
            allow(["iam:GetRole", "iam:DeleteRole", "iam:ListRolePolicies", "iam:GetRolePolicy",
                   "iam:DeleteRolePolicy", "iam:ListAttachedRolePolicies", "iam:DetachRolePolicy",
                   "iam:ListInstanceProfilesForRole", "iam:UntagRole"],
                  [f"arn:{p}:iam::{a}:role/{name}" for name in IAM_ROLES]),
            # AWS Config recorder and delivery channel actions have no resource-level permissions.
            allow(["config:StopConfigurationRecorder", "config:DeleteConfigurationRecorder",
                   "config:DeleteDeliveryChannel", "config:DescribeConfigurationRecorders",
                   "config:DescribeConfigurationRecorderStatus", "config:DescribeDeliveryChannels",
                   "config:DescribeDeliveryChannelStatus"], ["*"]),
            allow(["logs:DeleteLogGroup", "logs:DeleteRetentionPolicy"],
                  [f"arn:{p}:logs:{r}:{a}:log-group:{LOG_GROUP}", f"arn:{p}:logs:{r}:{a}:log-group:{LOG_GROUP}:*"]),
            allow(["logs:DescribeLogGroups"], ["*"]),  # read-only, list API
            allow(["budgets:ViewBudget", "budgets:ModifyBudget"], [f"arn:{p}:budgets::{a}:budget/{BUDGET}"]),
            allow(["sns:DeleteTopic", "sns:GetTopicAttributes", "sns:SetTopicAttributes",
                   "sns:ListSubscriptionsByTopic", "sns:Unsubscribe", "sns:UntagResource"],
                  [topic, f"{topic}:*"]),
            allow(["events:DeleteRule", "events:RemoveTargets", "events:DescribeRule", "events:ListTargetsByRule"],
                  [f"arn:{p}:events:{r}:{a}:rule/{RULE_PREFIX}*"]),
        ]
        self.role = iam.Role(
            self, "Role", role_name=ROLE_NAME,
            assumed_by=iam.ServicePrincipal("cloudformation.amazonaws.com"),
            description="CloudFormation service role: deletes only the MDR foundation, routing and trust-role stacks",
            inline_policies={"DeleteMdrStacks": iam.PolicyDocument(statements=statements)},
        )

    def grant_pass(self, grantee: iam.IGrantable) -> None:
        grantee.grant_principal.add_to_principal_policy(iam.PolicyStatement(
            actions=["iam:PassRole"], resources=[self.role.role_arn],
            conditions={"StringEquals": {"iam:PassedToService": "cloudformation.amazonaws.com"}}))
