"""AgentCore Runtime for the read-only agent (tasks 17.1/17.2/17.9 IaC; design §12).

* Code: direct code deployment (``CodeZip``). The asset is bundled locally: dependencies from
  ``agent/requirements.txt`` as ``manylinux2014_aarch64`` / CPython 3.13 wheels (Runtime default
  arm64, binary wheels only), plus ``agent/``, ``mdr_core/``, ``tools/`` and a ``main.py`` that
  starts ``agent.app``. Tests skip bundling with the ``aws:cdk:bundling-stacks`` context.
* Inbound: Cognito JWT authorizer (front-end App Client) and ``Authorization`` /
  ``X-Mdr-Session-Id`` on the request header allowlist; the agent verifies the token again.
* Execution role: logs, workload identity token, ``bedrock:InvokeModel*`` on the configured
  Claude Sonnet inference profile and its foundation models, and ``dynamodb:UpdateItem`` on
  ``MDR-AgentUsage`` only, ``CreateEvent`` / ``ListEvents`` on the short-term Memory, and
  ``bedrock:ApplyGuardrail`` on the agent Guardrail (and its cross-Region profile).
  No other AWS service permissions: tools run behind the Gateway.
* Memory: short-term only (no strategies, Req 10.6), events expire after
  ``MEMORY_EVENT_EXPIRY_DAYS`` (the shortest allowed value: keep as little history as possible).
"""

from __future__ import annotations

from pathlib import Path

from aws_cdk import IgnoreMode, RemovalPolicy, Stack
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_s3_assets as s3_assets
from constructs import Construct

from agent.limits import DEFAULT_MODEL_ID, DEFAULT_USAGE_TABLE
from agent.release import PARAMETER_NAME as RELEASE_PARAMETER

from .agent_guardrail import GUARDRAIL_PROFILE_ID, AgentGuardrail
from .bundling import LocalPythonBundle, bundling_options

ROOT = Path(__file__).resolve().parents[2]
SOURCE_PACKAGES = ("agent", "mdr_core", "tools")
MAIN_PY = 'from agent.app import app\n\nif __name__ == "__main__":\n    app.run()\n'
FORWARDED_HEADERS = ["Authorization", "X-Mdr-Session-Id"]
MEMORY_EVENT_EXPIRY_DAYS = 7


class AgentCoreRuntime(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, user_pool: cognito.IUserPool,
                 user_pool_client: cognito.IUserPoolClient, gateway_url: str, release_stage: str,
                 guardrail: "AgentGuardrail", model_id: str = DEFAULT_MODEL_ID) -> None:
        super().__init__(scope, construct_id)
        stack = Stack.of(self)
        region, account = stack.region, stack.account

        self.usage_table = dynamodb.Table(
            self, "UsageTable", table_name=DEFAULT_USAGE_TABLE,
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST, time_to_live_attribute="expiresAt",
            encryption=dynamodb.TableEncryption.AWS_MANAGED, removal_policy=RemovalPolicy.DESTROY)

        # Fingerprint the repo root limited to the packaged sources (and the pinned requirements),
        # so a change in mdr_core/ or tools/ also produces a new asset.
        code = s3_assets.Asset(
            self, "Code", path=str(ROOT), ignore_mode=IgnoreMode.GLOB,
            exclude=["**", ".*", "**/.*", *[f"!{p}" for p in SOURCE_PACKAGES],
                     *[f"!{p}/**" for p in SOURCE_PACKAGES], "**/__pycache__", "**/__pycache__/**", "**/*.pyc"],
            bundling=bundling_options(LocalPythonBundle(
                requirements=ROOT / "agent" / "requirements.txt", packages=SOURCE_PACKAGES,
                platform="manylinux2014_aarch64", extra_files={"main.py": MAIN_PY})))

        self.role = iam.Role(
            self, "Role",
            assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com",
                                            conditions={"StringEquals": {"aws:SourceAccount": account}}),
            description="MDR agent Runtime: model, usage counter and logs only; tools run behind the Gateway")
        code.grant_read(self.role)
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"],
            resources=[f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/*"]))
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT"],
            resources=[f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default",
                       f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default/*"]))
        base_model = model_id.split(".", 1)[1] if model_id.startswith(("us.", "eu.", "apac.", "global.")) else model_id
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            resources=[f"arn:aws:bedrock:{region}:{account}:inference-profile/{model_id}",
                       f"arn:aws:bedrock:*::foundation-model/{base_model}"]))
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["dynamodb:UpdateItem"], resources=[self.usage_table.table_arn]))
        # Observability, as listed for the Runtime execution role in the AgentCore docs: X-Ray has
        # no resource-level permissions; metrics are limited to the bedrock-agentcore namespace.
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules",
                     "xray:GetSamplingTargets"], resources=["*"]))
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["cloudwatch:PutMetricData"], resources=["*"],
            conditions={"StringEquals": {"cloudwatch:namespace": "bedrock-agentcore"}}))
        # Guardrail plus its cross-Region profile in every destination Region (Bedrock docs).
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:ApplyGuardrail"],
            resources=[guardrail.guardrail.attr_guardrail_arn,
                       f"arn:aws:bedrock:*:{account}:guardrail-profile/{GUARDRAIL_PROFILE_ID}"]))

        self.memory = agentcore.CfnMemory(
            self, "Memory", name="mdr_agent_memory", event_expiry_duration=MEMORY_EVENT_EXPIRY_DAYS,
            description="MDR agent short-term session memory (no long-term strategies)")
        self.role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents"],
            resources=[self.memory.attr_memory_arn]))

        discovery_url = (f"https://cognito-idp.{region}.amazonaws.com/{user_pool.user_pool_id}"
                         "/.well-known/openid-configuration")
        self.runtime = agentcore.CfnRuntime(
            self, "Runtime", agent_runtime_name="mdr_agent", role_arn=self.role.role_arn,
            description="MDR read-only deployment agent",
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                code_configuration=agentcore.CfnRuntime.CodeConfigurationProperty(
                    code=agentcore.CfnRuntime.CodeProperty(s3=agentcore.CfnRuntime.S3LocationProperty(
                        bucket=code.s3_bucket_name, prefix=code.s3_object_key)),
                    runtime="PYTHON_3_13", entry_point=["opentelemetry-instrument", "main.py"])),  # ADOT
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(network_mode="PUBLIC"),
            protocol_configuration="HTTP",
            authorizer_configuration=agentcore.CfnRuntime.AuthorizerConfigurationProperty(
                custom_jwt_authorizer=agentcore.CfnRuntime.CustomJWTAuthorizerConfigurationProperty(
                    discovery_url=discovery_url, allowed_clients=[user_pool_client.user_pool_client_id])),
            request_header_configuration=agentcore.CfnRuntime.RequestHeaderConfigurationProperty(
                request_header_allowlist=FORWARDED_HEADERS),
            environment_variables={
                "COGNITO_USER_POOL_ID": user_pool.user_pool_id,
                "COGNITO_CLIENT_IDS": user_pool_client.user_pool_client_id,
                "COGNITO_REGION": region,
                "MDR_AGENT_GATEWAY_URL": gateway_url,
                "MDR_AGENT_STAGE": release_stage,
                "MDR_AGENT_MODEL_ID": model_id,
                "MDR_AGENT_USAGE_TABLE": self.usage_table.table_name,
                "MDR_AGENT_MEMORY_ID": self.memory.attr_memory_id,
                "MDR_AGENT_GUARDRAIL_ID": guardrail.guardrail.attr_guardrail_id,
                "MDR_AGENT_GUARDRAIL_VERSION": guardrail.version.attr_version,
                "MDR_AGENT_RELEASE_PARAM": RELEASE_PARAMETER,
            })
        self.runtime.node.add_dependency(self.role)
