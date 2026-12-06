"""MDR Deploy Wizard - Bootstrap Stack.

This stack deploys the entire MDR tool into the customer's AWS account:
- S3 bucket for frontend SPA (HTTPS REST endpoint)
- API Gateway + Lambda (API layer)
- Step Functions (orchestration)
- DynamoDB (deployment state)
- Cognito (user authentication)
- S3 bucket for CFN templates
"""

from pathlib import Path

from aws_cdk import (
    IgnoreMode,
    Stack,
    RemovalPolicy,
    Duration,
    CfnOutput,
    aws_s3 as s3,
    aws_dynamodb as dynamodb,
    aws_cognito as cognito,
    aws_lambda as lambda_,
    aws_apigateway as apigw,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
    aws_iam as iam,
    aws_logs as logs,
)
from constructs import Construct

from mdr_core.contract.api_contract import API_CONTRACT

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _lambda_code(*, include_tools: bool = False) -> lambda_.Code:
    """Lambda asset from the project root: only ``mdr_core/`` and ``lambdas/`` (plus ``tools/`` for tool Lambdas).

    With ``tools/`` the asset is bundled: ``lambdas/requirements.txt`` (PyJWT[crypto], needed by the
    tool Lambdas to verify Cognito tokens) as x86_64 wheels plus the sources (infra/stacks/bundling.py).
    """
    tools = ["!tools", "!tools/**"] if include_tools else []
    bundling = None
    if include_tools:
        from .bundling import LocalPythonBundle, bundling_options

        bundling = bundling_options(LocalPythonBundle(
            requirements=PROJECT_ROOT / "lambdas" / "requirements.txt",
            packages=("mdr_core", "lambdas", "tools"), platform="manylinux2014_x86_64"))
    return lambda_.Code.from_asset(
        str(PROJECT_ROOT),
        ignore_mode=IgnoreMode.GLOB,
        exclude=[
            "**", ".*", "**/.*",  # glob "**" does not match dotfiles
            "!mdr_core", "!mdr_core/**",
            "!lambdas", "!lambdas/**",
            *tools,
            "**/__pycache__", "**/__pycache__/**", "**/*.pyc", "**/tests/**",
        ],
        bundling=bundling,
    )


def _ensure_resource(root: apigw.IResource, path: str) -> apigw.IResource:
    resource = root
    for part in [p for p in path.split("/") if p]:
        resource = resource.get_resource(part) or resource.add_resource(part)
    return resource


class BootstrapStack(Stack):
    """Main bootstrap stack that deploys the MDR tool into customer account."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ─── S3: Frontend SPA Hosting ───────────────────────────────────
        self.frontend_bucket = s3.Bucket(
            self,
            "FrontendBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
        )

        # ─── S3: CFN Templates Store ───────────────────────────────────
        self.templates_bucket = s3.Bucket(
            self,
            "TemplatesBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
        )

        # ─── DynamoDB: Deployment State ─────────────────────────────────
        self.state_table = dynamodb.Table(
            self,
            "DeploymentState",
            table_name="MDR-DeploymentState",
            partition_key=dynamodb.Attribute(
                name="deploymentId", type=dynamodb.AttributeType.STRING
            ),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            removal_policy=RemovalPolicy.DESTROY,
        )

        frontend_origin = f"https://{self.frontend_bucket.bucket_regional_domain_name}"

        # ─── Cognito: User Authentication ───────────────────────────────
        self.user_pool = cognito.UserPool(
            self,
            "UserPool",
            user_pool_name="MDR-Tool-Users",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            password_policy=cognito.PasswordPolicy(
                min_length=8,
                require_lowercase=True,
                require_uppercase=True,
                require_digits=True,
                require_symbols=True,
            ),
            feature_plan=cognito.FeaturePlan.ESSENTIALS,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # Authorization code grant with PKCE (public client, no secret) + SRP. No implicit grant and
        # no USER_PASSWORD_AUTH, so tokens never travel in URL fragments and passwords are never
        # sent to Cognito in clear (task 15.6, Req 9.2).
        callback_url = (
            self.node.try_get_context("frontendCallbackUrl") or f"{frontend_origin}/index.html"
        )
        self.user_pool_client = self.user_pool.add_client(
            "WebClient",
            user_pool_client_name="MDR-Web-Client",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(user_srp=True, user_password=False),
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True, implicit_code_grant=False),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL],
                callback_urls=[callback_url],
                logout_urls=[callback_url],
            ),
        )

        # Role groups. The Pre Token Generation trigger maps the highest one to the ``mdr_role`` claim.
        for group_name, precedence in (("MdrAdmin", 0), ("MdrOperator", 1), ("MdrViewer", 2)):
            cognito.CfnUserPoolGroup(
                self,
                f"{group_name}Group",
                user_pool_id=self.user_pool.user_pool_id,
                group_name=group_name,
                precedence=precedence,
                description=f"MDR role: {group_name}",
            )

        # Pre Token Generation V2 trigger (task 15.8 owns the handler). V2 events can customize the
        # access token, which requires the Cognito Essentials or Plus feature plan (set above).
        self.pre_token_fn = lambda_.Function(
            self,
            "PreTokenFn",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="lambdas.pre_token.handler.lambda_handler",
            code=_lambda_code(),
            timeout=Duration.seconds(5),
            memory_size=128,
        )
        self.user_pool.add_trigger(
            cognito.UserPoolOperation.PRE_TOKEN_GENERATION_CONFIG,
            self.pre_token_fn,
            cognito.LambdaVersion.V2_0,
        )

        # Shared Lambda configuration: DynamoDB state, never local files (Req 3.7, 4.3, 4.5).
        common_state_env = {
            "LOCAL_MODE": "false",
            "STATE_BACKEND": "dynamodb",
            "STATE_TABLE_NAME": self.state_table.table_name,
        }
        # tools/ is included: the API Lambda serves the approval routes (tools.approval_service).
        code = _lambda_code(include_tools=True)

        # Own log group (retention + the approval audit metric filters, task 20.5). A new name
        # avoids clashing with an existing default /aws/lambda/MDR-ApiHandler group.
        self.api_log_group = logs.LogGroup(
            self,
            "ApiHandlerLogs",
            log_group_name="/mdr/api-handler",
            retention=logs.RetentionDays.ONE_YEAR,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # ─── Lambda: API Handler ────────────────────────────────────────
        self.api_lambda = lambda_.Function(
            self,
            "ApiHandler",
            function_name="MDR-ApiHandler",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="lambdas.api.handler.lambda_handler",
            code=code,
            timeout=Duration.seconds(30),
            memory_size=256,
            log_group=self.api_log_group,
            environment={
                **common_state_env,
                "TEMPLATES_BUCKET": self.templates_bucket.bucket_name,
                "ALLOWED_ORIGINS": frontend_origin,
                # /cleanup* have no approval gate before Phase 5 and exceed the 30 s timeout.
                "MDR_ENABLE_DESTRUCTIVE_API": "false",
            },
        )

        # Grant Lambda access to DynamoDB and S3
        self.state_table.grant_read_write_data(self.api_lambda)
        self.templates_bucket.grant_read(self.api_lambda)

        # Grant Lambda permissions for MDR security services deployment
        self.api_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=["sts:AssumeRole"],
                resources=["arn:aws:iam::*:role/MDR-CrossAccount-Role"],
            )
        )

        # ─── Lambda: Orchestrator (Step Functions tasks) ────────────────
        self.orchestrator_lambda = lambda_.Function(
            self,
            "OrchestratorHandler",
            function_name="MDR-Orchestrator",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="lambdas.orchestrator.handler.lambda_handler",
            code=code,
            timeout=Duration.minutes(5),
            memory_size=256,
            environment={
                **common_state_env,
                "TEMPLATES_BUCKET": self.templates_bucket.bucket_name,
            },
        )

        self.state_table.grant_read_write_data(self.orchestrator_lambda)
        self.templates_bucket.grant_read(self.orchestrator_lambda)

        # Grant orchestrator permissions for CloudFormation operations
        self.orchestrator_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "cloudformation:CreateStack",
                    "cloudformation:UpdateStack",
                    "cloudformation:DescribeStacks",
                    "cloudformation:DescribeStackEvents",
                    "cloudformation:GetTemplate",
                ],
                resources=[
                    f"arn:aws:cloudformation:{self.region}:{self.account}:stack/mdr-*"
                ],
            )
        )
        self.orchestrator_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "guardduty:CreateDetector",
                    "guardduty:ListDetectors",
                    "guardduty:GetDetector",
                    "guardduty:UpdateDetector",
                    "securityhub:EnableSecurityHub",
                    "securityhub:GetEnabledStandards",
                    "securityhub:BatchEnableStandards",
                    "securityhub:GetFindings",
                    "config:DescribeConfigurationRecorders",
                    "config:PutConfigurationRecorder",
                    "config:StartConfigurationRecorder",
                    "events:PutRule",
                    "events:PutTargets",
                    "events:DescribeRule",
                    "sns:CreateTopic",
                    "sns:Subscribe",
                    "sns:Publish",
                ],
                resources=["*"],
            )
        )
        self.orchestrator_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=["iam:PassRole"],
                resources=[
                    f"arn:aws:iam::{self.account}:role/mdr-*"
                ],
            )
        )

        # ─── Lambda: Compliance & Verification (Phase 5) ───────────────
        self.compliance_lambda = lambda_.Function(
            self,
            "ComplianceHandler",
            function_name="MDR-Compliance",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="lambdas.compliance.handler.lambda_handler",
            code=code,
            timeout=Duration.seconds(60),
            memory_size=256,
            environment={
                **common_state_env,
                "ALLOWED_ORIGINS": frontend_origin,
            },
        )

        self.compliance_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "securityhub:GetFindings",
                    "securityhub:GetEnabledStandards",
                    "guardduty:ListDetectors",
                    "guardduty:GetDetector",
                    "events:ListRules",
                    "sns:ListTopics",
                    "sns:ListSubscriptionsByTopic",
                    "cloudformation:DescribeStacks",
                ],
                resources=["*"],
            )
        )

        # ─── Step Functions: Deployment State Machine ───────────────────
        deploy_task = tasks.LambdaInvoke(
            self,
            "DeployPhase",
            lambda_function=self.orchestrator_lambda,
            payload=sfn.TaskInput.from_object(
                {
                    "action": "deploy",
                    "phase.$": "$.phase",
                    "deploymentId.$": "$.deploymentId",
                    "params.$": "$.params",
                }
            ),
            result_path="$.deployResult",
        )

        check_status_task = tasks.LambdaInvoke(
            self,
            "CheckStatus",
            lambda_function=self.orchestrator_lambda,
            payload=sfn.TaskInput.from_object(
                {
                    "action": "check_status",
                    "phase.$": "$.phase",
                    "deploymentId.$": "$.deploymentId",
                    "stackId.$": "$.deployResult.Payload.stackId",
                }
            ),
            result_path="$.statusResult",
        )

        wait_state = sfn.Wait(
            self,
            "WaitForStack",
            time=sfn.WaitTime.duration(Duration.seconds(15)),
        )

        success_state = sfn.Succeed(self, "DeploymentComplete")
        fail_state = sfn.Fail(
            self, "DeploymentFailed", cause="Stack deployment failed"
        )

        # Choice: is stack complete?
        is_complete = sfn.Choice(self, "IsStackComplete")
        is_complete.when(
            sfn.Condition.string_equals("$.statusResult.Payload.status", "COMPLETE"),
            success_state,
        )
        is_complete.when(
            sfn.Condition.string_equals("$.statusResult.Payload.status", "FAILED"),
            fail_state,
        )
        is_complete.otherwise(wait_state)

        # Wire: wait → check → choice
        wait_state.next(check_status_task)
        check_status_task.next(is_complete)

        # Main chain: deploy → (P2 is finished by the deploy step) → check → choice
        deployed = sfn.Choice(self, "IsDeployComplete")
        deployed.when(
            sfn.Condition.string_equals("$.deployResult.Payload.status", "COMPLETE"),
            success_state,
        )
        deployed.when(
            sfn.Condition.string_equals("$.deployResult.Payload.status", "FAILED"),
            fail_state,
        )
        deployed.otherwise(check_status_task)
        definition = deploy_task.next(deployed)

        self.state_machine = sfn.StateMachine(
            self,
            "DeployStateMachine",
            state_machine_name="MDR-DeployOrchestrator",
            definition_body=sfn.DefinitionBody.from_chainable(definition),
            timeout=Duration.hours(1),
        )

        # ─── Approvals (Phase 4, design §13): pending -> approved (frontend only) -> used
        self.approvals_table = dynamodb.Table(
            self,
            "ApprovalsTable",
            table_name="MDR-AgentApprovals",
            partition_key=dynamodb.Attribute(name="approvalId", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="expiresAt",
            encryption=dynamodb.TableEncryption.AWS_MANAGED,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.DESTROY,
        )
        # Approval API (task 20.5): create, read and the PENDING -> APPROVED/REJECTED transitions.
        self.api_lambda.add_environment("APPROVALS_TABLE_NAME", self.approvals_table.table_name)
        self.api_lambda.add_to_role_policy(
            iam.PolicyStatement(
                actions=["dynamodb:PutItem", "dynamodb:GetItem", "dynamodb:UpdateItem"],
                resources=[self.approvals_table.table_arn],
            )
        )
        from .approval_alarms import DEFAULT_BURST_THRESHOLD, ApprovalAuditAlarms

        self.approval_alarms = ApprovalAuditAlarms(
            self,
            "ApprovalAuditAlarms",
            log_group=self.api_log_group,
            burst_threshold=int(self.node.try_get_context("approvalBurstThreshold") or DEFAULT_BURST_THRESHOLD),
        )

        # ─── Tool Lambdas for AgentCore Gateway (Phase 1; not wired to a Gateway yet) ──
        from .cleanup_role import CleanupExecutionRole
        from .tool_stack import ToolLambdas

        # CloudFormation service role for deleting the MDR stacks (Phase 5).
        self.cleanup_role = CleanupExecutionRole(self, "CleanupExecutionRole")

        self.tools = ToolLambdas(
            self,
            "ToolLambdas",
            code=_lambda_code(include_tools=True),
            state_table=self.state_table,
            state_machine=self.state_machine,
            templates_bucket=self.templates_bucket,
            approvals_table=self.approvals_table,
            cognito_user_pool_id=self.user_pool.user_pool_id,
            cognito_client_ids=self.user_pool_client.user_pool_client_id,
            cleanup_role=self.cleanup_role,
        )

        # ─── AgentCore Gateway (optional; creates no AgentCore resources unless enabled) ──
        # Enable with ``-c enableAgentCore=true``. Creating AgentCore resources needs user confirmation.
        self.agentcore_gateway = None
        if str(self.node.try_get_context("enableAgentCore")).lower() == "true":
            from .agentcore_gateway import AgentCoreGateway

            self.agentcore_gateway = AgentCoreGateway(
                self,
                "AgentCoreGateway",
                tools=self.tools,
                user_pool=self.user_pool,
                user_pool_client=self.user_pool_client,
                # Release stage forbids (design §11); SHADOW unless -c releaseStage=... is given.
                release_stage=str(self.node.try_get_context("releaseStage") or "SHADOW"),
            )

            from .agent_guardrail import AgentGuardrail
            from .agentcore_runtime import AgentCoreRuntime

            self.agent_guardrail = AgentGuardrail(self, "AgentGuardrail")
            self.agentcore_runtime = AgentCoreRuntime(
                self,
                "AgentCoreRuntime",
                user_pool=self.user_pool,
                user_pool_client=self.user_pool_client,
                gateway_url=self.agentcore_gateway.gateway.attr_gateway_url,
                release_stage=str(self.node.try_get_context("releaseStage") or "SHADOW"),
                guardrail=self.agent_guardrail,
            )

            from .release_ops import ReleaseOps

            self.release_ops = ReleaseOps(
                self,
                "ReleaseOps",
                runtime_role=self.agentcore_runtime.role,
                tool_functions=[self.tools.read_fn, self.tools.change_fn, self.tools.destructive_fn],
                api_function=self.api_lambda,
                api_log_group=self.api_log_group,
            )

            from .agent_budget import DEFAULT_MONTHLY_USD, DEFAULT_SERVICES, AgentBudget

            services = self.node.try_get_context("budgetServices")
            self.agent_budget = AgentBudget(
                self,
                "AgentBudget",
                monthly_usd=float(self.node.try_get_context("budgetMonthlyUsd") or DEFAULT_MONTHLY_USD),
                services=str(services).split(",") if services else DEFAULT_SERVICES,
                alert_email=self.node.try_get_context("budgetAlertEmail") or None,
            )

        # ─── API Gateway ────────────────────────────────────────────────
        self.api = apigw.RestApi(
            self,
            "MdrApi",
            rest_api_name="MDR-Tool-API",
            description="MDR Deploy Wizard API",
            default_cors_preflight_options=apigw.CorsOptions(
                allow_origins=[frontend_origin],
                allow_methods=["GET", "POST", "OPTIONS"],
                allow_headers=["Content-Type", "Authorization"],
            ),
        )

        # Cognito Authorizer
        authorizer = apigw.CognitoUserPoolsAuthorizer(
            self,
            "CognitoAuthorizer",
            cognito_user_pools=[self.user_pool],
        )

        # Routes are generated from API_CONTRACT so they always match the Dev_Server and the
        # frontend (Req 5.2). Every route, including /auth, requires the Cognito authorizer:
        # /auth writes deployment records and must not be callable anonymously.
        integrations = {
            "api": apigw.LambdaIntegration(self.api_lambda),
            "compliance": apigw.LambdaIntegration(self.compliance_lambda),
        }
        for route in API_CONTRACT:
            _ensure_resource(self.api.root, route.path).add_method(
                route.method,
                integrations[route.target],
                authorizer=authorizer,
                authorization_type=apigw.AuthorizationType.COGNITO,
            )

        # Grant API Lambda permission to start Step Functions executions
        self.state_machine.grant_start_execution(self.api_lambda)
        self.api_lambda.add_environment(
            "STATE_MACHINE_ARN", self.state_machine.state_machine_arn
        )

        # ─── Outputs ───────────────────────────────────────────────────
        CfnOutput(self, "FrontendBucketName", value=self.frontend_bucket.bucket_name)
        CfnOutput(
            self,
            "FrontendUrl",
            value=self.frontend_bucket.bucket_regional_domain_name,
        )
        CfnOutput(self, "ApiUrl", value=self.api.url)
        CfnOutput(self, "UserPoolId", value=self.user_pool.user_pool_id)
        CfnOutput(
            self, "UserPoolClientId", value=self.user_pool_client.user_pool_client_id
        )
        CfnOutput(
            self, "StateMachineArn", value=self.state_machine.state_machine_arn
        )
