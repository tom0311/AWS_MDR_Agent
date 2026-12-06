"""Three tool Lambdas and three IAM roles for the AgentCore Gateway Targets (task 13.9; Req 8.6, 8.7).

- ``mdr-read-tools``: read/describe/list only, plus read access to the state table.
- ``mdr-change-tools``: what the CHANGE tools do directly (start the deploy state machine,
  account hardening, SNS subscribe/publish on the MDR topic, state writes). Stack
  creation itself runs in the existing Orchestrator, so this role has no CloudFormation
  write actions.
- ``mdr-destructive-tools``: deletion of the fixed MDR stacks, MDR buckets and ASR log
  groups, plus state writes. Not shared with the change role.

No role has ``sts:AssumeRole`` (decision D3). Every action is listed explicitly.
``resources=["*"]`` appears only for List/Describe/Get APIs and account-level settings
that do not support resource-level permissions.

Known limitation (Phase 5 item): CloudFormation deletes stack resources with the
caller's permissions unless the stack has a service role. The destructive role can
delete the stacks, but deleting their resources (CloudTrail, Config, ASR nested stacks)
needs either those permissions or a CloudFormation service role; neither is granted here.
"""

from __future__ import annotations

from aws_cdk import Duration, Stack
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_stepfunctions as sfn
from constructs import Construct

from mdr_core.services.cleanup import CLEANUP_STACKS

READ_ACTIONS_ACCOUNT_WIDE = [
    # CloudFormation (list/describe do not support resource-level restrictions for all calls)
    "cloudformation:DescribeStacks",
    "cloudformation:DescribeStackEvents",
    "cloudformation:ListStackResources",
    # Detection
    "guardduty:ListDetectors",
    "guardduty:GetDetector",
    "securityhub:DescribeHub",
    "securityhub:GetEnabledStandards",
    "securityhub:GetFindings",
    "access-analyzer:ListAnalyzers",
    # Prerequisites
    "iam:GetAccountSummary",
    "iam:ListUsers",
    "iam:ListAttachedUserPolicies",
    "iam:ListGroupsForUser",
    "iam:ListAttachedGroupPolicies",
    "iam:GetAccountPasswordPolicy",
    "iam:GetRole",
    "cloudtrail:ListTrails",
    "config:DescribeConfigurationRecorders",
    "config:DescribeConfigurationRecorderStatus",
    "ec2:DescribeVpcs",
    "ec2:DescribeFlowLogs",
    "ec2:GetEbsEncryptionByDefault",
    "budgets:ViewBudget",
    "s3:GetAccountPublicAccessBlock",
    "support:DescribeTrustedAdvisorChecks",
    "logs:DescribeLogGroups",
    # Routing
    "sns:ListTopics",
    "sns:ListSubscriptionsByTopic",
    "events:DescribeRule",
    "events:ListRules",
    # Remediation history
    "states:ListStateMachines",
    "states:ListExecutions",
    "states:DescribeExecution",
]


def _statement(actions, resources) -> iam.PolicyStatement:
    return iam.PolicyStatement(actions=list(actions), resources=list(resources))


class ToolLambdas(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, code: lambda_.Code, state_table: dynamodb.ITable,
                 state_machine: sfn.IStateMachine, templates_bucket: s3.IBucket,
                 approvals_table: dynamodb.ITable | None = None, cognito_user_pool_id: str = "",
                 cognito_client_ids: str = "", cleanup_role=None) -> None:
        super().__init__(scope, construct_id)
        stack = Stack.of(self)
        account, region, partition = stack.account, stack.region, stack.partition
        mdr_stacks = [f"arn:{partition}:cloudformation:{region}:{account}:stack/{name}/*" for name in CLEANUP_STACKS]
        mdr_topic = f"arn:{partition}:sns:{region}:{account}:mdr-security-alerts"

        common_env = {
            "LOCAL_MODE": "false",
            "STATE_BACKEND": "dynamodb",
            "STATE_TABLE_NAME": state_table.table_name,
            "TEMPLATES_BUCKET": templates_bucket.bucket_name,
            "MDR_TOOL_ACCOUNT_ID": account,
            "ALLOWED_REGIONS": region,
            "CREDENTIAL_MODE": "default",
        }
        if cognito_user_pool_id and cognito_client_ids:  # tools verify the caller's access token themselves
            common_env.update({"COGNITO_USER_POOL_ID": cognito_user_pool_id, "COGNITO_CLIENT_IDS": cognito_client_ids,
                               "COGNITO_REGION": region})
        approval_env = {"APPROVALS_TABLE_NAME": approvals_table.table_name} if approvals_table is not None else {}

        def make(name: str, target: str, timeout: Duration, statements: list[iam.PolicyStatement],
                 extra_env: dict | None = None) -> lambda_.Function:
            role = iam.Role(
                self, f"{name}Role",
                assumed_by=iam.ServicePrincipal("lambda.amazonaws.com"),
                description=f"Execution role for the {target} tool Lambda",
                managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name(
                    "service-role/AWSLambdaBasicExecutionRole")],
            )
            for st in statements:
                role.add_to_policy(st)
            fn = lambda_.Function(
                self, name,
                function_name=target,
                runtime=lambda_.Runtime.PYTHON_3_13,
                handler=f"tools.{target.split('-')[1]}.handler.lambda_handler",
                code=code,
                role=role,
                timeout=timeout,
                memory_size=256,
                environment={**common_env, "MDR_TOOL_TARGET": target, **(extra_env or {})},
            )
            return fn

        read_statements = [_statement(READ_ACTIONS_ACCOUNT_WIDE, ["*"])]
        self.read_fn = make("ReadTools", "mdr-read-tools", Duration.seconds(60), read_statements)
        state_table.grant_read_data(self.read_fn)

        change_statements = [
            _statement(["states:StartExecution"], [state_machine.state_machine_arn]),
            _statement(["sns:Subscribe", "sns:Publish", "sns:ListSubscriptionsByTopic"], [mdr_topic]),
            _statement(["sns:ListTopics", "s3:PutAccountPublicAccessBlock", "ec2:EnableEbsEncryptionByDefault",
                        "iam:UpdateAccountPasswordPolicy", "access-analyzer:ListAnalyzers",
                        "access-analyzer:CreateAnalyzer"], ["*"]),
        ]
        self.change_fn = make("ChangeTools", "mdr-change-tools", Duration.seconds(30), change_statements,
                              {"STATE_MACHINE_ARN": state_machine.state_machine_arn, **approval_env})
        state_table.grant_read_write_data(self.change_fn)

        destructive_statements = [
            _statement(["cloudformation:DeleteStack", "cloudformation:DescribeStacks",
                        "cloudformation:ListStackResources"], mdr_stacks),
            # DescribeStacks on a stack that no longer exists is authorized against "*".
            _statement(["cloudformation:DescribeStacks", "logs:DescribeLogGroups"], ["*"]),
            _statement(["s3:ListBucket", "s3:ListBucketVersions", "s3:DeleteBucket"],
                       [f"arn:{partition}:s3:::mdr-*"]),
            _statement(["s3:DeleteObject", "s3:DeleteObjectVersion"], [f"arn:{partition}:s3:::mdr-*/*"]),
            _statement(["logs:DeleteLogGroup"],
                       [f"arn:{partition}:logs:{region}:{account}:log-group:SO0111*",
                        f"arn:{partition}:logs:{region}:{account}:log-group:/aws/lambda/SO0111*"]),
        ]
        cleanup_env = {"CLEANUP_ROLE_ARN": cleanup_role.role.role_arn} if cleanup_role is not None else {}
        self.destructive_fn = make("DestructiveTools", "mdr-destructive-tools", Duration.minutes(15),
                                   destructive_statements, {**approval_env, **cleanup_env})
        if cleanup_role is not None:
            cleanup_role.grant_pass(self.destructive_fn)
        state_table.grant_read_write_data(self.destructive_fn)

        # Approvals: consume only (conditional UpdateItem, GetItem for the denial reason). Tools can
        # neither create nor approve; the read tools get no access at all.
        if approvals_table is not None:
            for fn in (self.change_fn, self.destructive_fn):
                fn.add_to_role_policy(_statement(["dynamodb:GetItem", "dynamodb:UpdateItem"],
                                                 [approvals_table.table_arn]))
