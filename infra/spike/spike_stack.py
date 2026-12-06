"""AgentCore spike stack (task 15.0, S2–S5). Test account only; destroyed after the spike.

Everything is prefixed ``mdr-spike``. The tool Lambdas only echo what the Gateway
delivered and touch no AWS resource; the Runtime agent calls no model. Spike-only
differences from the product stack:
- the Cognito client also allows USER_PASSWORD_AUTH so tokens can be fetched from the
  CLI for test users (the product client allows the code flow only);
- the Policy Engine runs in ENFORCE mode with the rendered MDR Cedar policies.
"""

from __future__ import annotations

import re
from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_s3_assets as s3_assets
from constructs import Construct

from infra.policy.render import render_set
from tools.catalog import mcp_tool_definitions

from ..stacks.agentcore_gateway import _schema

# Authorization is a restricted header: it cannot be allowlisted on a Target (deploy error
# "Header 'Authorization' is restricted"); the REQUEST interceptor supplies it instead.
TARGET_HEADERS = ["x-mdr-session-id"]

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGETS = ("mdr-read-tools", "mdr-change-tools", "mdr-destructive-tools")
PLACEHOLDER_ARN = "arn:aws:bedrock-agentcore:us-east-1:000000000000:gateway/placeholder"


def split_cedar(text: str) -> list[str]:
    """Split a rendered policy file into single statements (comments removed)."""
    body = "\n".join(line for line in text.splitlines() if not line.strip().startswith("//"))
    return [s.strip() + ";" for s in re.split(r";\s*(?:\n|$)", body) if s.strip()]


class SpikeStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, stage: str = "DESTRUCTIVE_OPERATIONS",
                 with_policies: bool = True, **kw) -> None:
        super().__init__(scope, construct_id, **kw)
        region, account = self.region, self.account

        # ─── Cognito ───────────────────────────────────────────────────────
        pre_token = lambda_.Function(
            self, "PreToken", function_name="mdr-spike-pre-token", runtime=lambda_.Runtime.PYTHON_3_13,
            handler="pre_token.handler.lambda_handler", code=lambda_.Code.from_asset(str(ROOT / "lambdas"),
                                                                                     exclude=["**/__pycache__"]),
            timeout=Duration.seconds(5))
        pool = cognito.UserPool(
            self, "Users", user_pool_name="mdr-spike-users", self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(username=True), feature_plan=cognito.FeaturePlan.ESSENTIALS,
            removal_policy=RemovalPolicy.DESTROY)
        pool.add_trigger(cognito.UserPoolOperation.PRE_TOKEN_GENERATION_CONFIG, pre_token,
                         cognito.LambdaVersion.V2_0)
        client = pool.add_client("Client", user_pool_client_name="mdr-spike-client", generate_secret=False,
                                 auth_flows=cognito.AuthFlow(user_password=True, user_srp=True))
        for i, group in enumerate(("MdrAdmin", "MdrOperator", "MdrViewer")):
            cognito.CfnUserPoolGroup(self, f"Group{group}", user_pool_id=pool.user_pool_id, group_name=group,
                                     precedence=i)
        discovery = f"https://cognito-idp.{region}.amazonaws.com/{pool.user_pool_id}/.well-known/openid-configuration"

        # ─── Echo tool Lambdas ─────────────────────────────────────────────
        echo_code = lambda_.Code.from_asset(str(HERE / "tool_echo"))
        functions = {
            t: lambda_.Function(self, f"Echo{i}", function_name=f"mdr-spike-{t.split('-')[1]}-tools",
                                runtime=lambda_.Runtime.PYTHON_3_13, handler="handler.lambda_handler",
                                code=echo_code, timeout=Duration.seconds(10))
            for i, t in enumerate(TARGETS)
        }

        # ─── Policy Engine ─────────────────────────────────────────────────
        engine = agentcore.CfnPolicyEngine(self, "PolicyEngine", name="mdr_spike_pe",
                                           description="MDR spike policy engine")

        # ─── Gateway REQUEST interceptor (forwards Authorization) ──────────
        interceptor = lambda_.Function(
            self, "Interceptor", function_name="mdr-spike-interceptor", runtime=lambda_.Runtime.PYTHON_3_13,
            handler="handler.lambda_handler", code=lambda_.Code.from_asset(str(HERE / "interceptor")),
            timeout=Duration.seconds(5))

        # ─── Gateway ───────────────────────────────────────────────────────
        gw_role = iam.Role(self, "GatewayRole", assumed_by=iam.ServicePrincipal(
            "bedrock-agentcore.amazonaws.com", conditions={"StringEquals": {"aws:SourceAccount": account}}))
        gw_role.add_to_policy(iam.PolicyStatement(actions=["lambda:InvokeFunction"],
                                                  resources=[f.function_arn for f in functions.values()] + [interceptor.function_arn]))
        # Policy evaluation by the Gateway (spike S4 records whether this is required).
        gw_role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions",
                     "bedrock-agentcore:GetPolicyEngine"],
            resources=[engine.attr_policy_engine_arn, f"{engine.attr_policy_engine_arn}/*",
                       f"arn:aws:bedrock-agentcore:{region}:{account}:gateway/*"]))
        gateway = agentcore.CfnGateway(
            self, "Gateway", name="mdr-spike-gw", protocol_type="MCP", authorizer_type="CUSTOM_JWT",
            authorizer_configuration=agentcore.CfnGateway.AuthorizerConfigurationProperty(
                custom_jwt_authorizer=agentcore.CfnGateway.CustomJWTAuthorizerConfigurationProperty(
                    discovery_url=discovery, allowed_clients=[client.user_pool_client_id])),
            policy_engine_configuration=agentcore.CfnGateway.GatewayPolicyEngineConfigurationProperty(
                arn=engine.attr_policy_engine_arn, mode="ENFORCE"),
            interceptor_configurations=[agentcore.CfnGateway.GatewayInterceptorConfigurationProperty(
                interception_points=["REQUEST"],
                interceptor=agentcore.CfnGateway.InterceptorConfigurationProperty(
                    lambda_=agentcore.CfnGateway.LambdaInterceptorConfigurationProperty(arn=interceptor.function_arn)),
                input_configuration=agentcore.CfnGateway.InterceptorInputConfigurationProperty(
                    pass_request_headers=True))],
            exception_level="DEBUG", role_arn=gw_role.role_arn)
        gateway.node.add_dependency(gw_role)

        for i, (name, fn) in enumerate(functions.items()):
            defs = [agentcore.CfnGatewayTarget.ToolDefinitionProperty(
                name=d["name"], description=d["description"], input_schema=_schema(d["inputSchema"]))
                for d in mcp_tool_definitions(name)]
            agentcore.CfnGatewayTarget(
                self, f"Target{i}", name=name, gateway_identifier=gateway.attr_gateway_identifier,
                credential_provider_configurations=[agentcore.CfnGatewayTarget.CredentialProviderConfigurationProperty(
                    credential_provider_type="GATEWAY_IAM_ROLE")],
                metadata_configuration=agentcore.CfnGatewayTarget.MetadataConfigurationProperty(
                    allowed_request_headers=TARGET_HEADERS),
                target_configuration=agentcore.CfnGatewayTarget.TargetConfigurationProperty(
                    mcp=agentcore.CfnGatewayTarget.McpTargetConfigurationProperty(
                        lambda_=agentcore.CfnGatewayTarget.McpLambdaTargetConfigurationProperty(
                            lambda_arn=fn.function_arn,
                            tool_schema=agentcore.CfnGatewayTarget.ToolSchemaProperty(inline_payload=defs)))))

        # ─── Policies (rendered MDR Cedar files) ───────────────────────────
        # Spike S4: policies can be created one by one with the CLI instead (with_policies=False)
        # to read each policy's full validation findings, which CloudFormation truncates.
        n = 0
        texts = render_set(stage, gateway_arn=PLACEHOLDER_ARN, account_id=account,
                           allowed_regions=[region]) if with_policies else []
        for text in texts:
            for statement in split_cedar(text):
                agentcore.CfnPolicy(
                    self, f"Policy{n}", name=f"mdr_spike_p{n}", policy_engine_id=engine.attr_policy_engine_id,
                    definition=agentcore.CfnPolicy.PolicyDefinitionProperty(
                        cedar=agentcore.CfnPolicy.CedarPolicyProperty(
                            statement=statement.replace(PLACEHOLDER_ARN, gateway.attr_gateway_arn))),
                ).node.add_dependency(gateway)
                n += 1

        # ─── Runtime (echo agent, no model) ────────────────────────────────
        agent_zip = s3_assets.Asset(self, "AgentCode", path=str(HERE / "agent"))
        rt_role = iam.Role(self, "RuntimeRole", assumed_by=iam.ServicePrincipal(
            "bedrock-agentcore.amazonaws.com", conditions={"StringEquals": {"aws:SourceAccount": account}}))
        agent_zip.grant_read(rt_role)
        rt_role.add_to_policy(iam.PolicyStatement(
            actions=["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams",
                     "logs:PutResourcePolicy"],
            resources=[f"arn:aws:logs:{region}:{account}:log-group:/aws/bedrock-agentcore/runtimes/*"]))
        rt_role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT"],
            resources=[f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default",
                       f"arn:aws:bedrock-agentcore:{region}:{account}:workload-identity-directory/default/*"]))
        runtime = agentcore.CfnRuntime(
            self, "Runtime", agent_runtime_name="mdr_spike_agent", role_arn=rt_role.role_arn,
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                code_configuration=agentcore.CfnRuntime.CodeConfigurationProperty(
                    code=agentcore.CfnRuntime.CodeProperty(s3=agentcore.CfnRuntime.S3LocationProperty(
                        bucket=agent_zip.s3_bucket_name, prefix=agent_zip.s3_object_key)),
                    runtime="PYTHON_3_13", entry_point=["main.py"])),
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(network_mode="PUBLIC"),
            protocol_configuration="HTTP",
            authorizer_configuration=agentcore.CfnRuntime.AuthorizerConfigurationProperty(
                custom_jwt_authorizer=agentcore.CfnRuntime.CustomJWTAuthorizerConfigurationProperty(
                    discovery_url=discovery, allowed_clients=[client.user_pool_client_id])),
            request_header_configuration=agentcore.CfnRuntime.RequestHeaderConfigurationProperty(
                request_header_allowlist=["Authorization", "X-Mdr-Session-Id"]),
            environment_variables={"GATEWAY_URL": gateway.attr_gateway_url})
        runtime.node.add_dependency(rt_role)

        # ─── Memory (short-term only, S5) ──────────────────────────────────
        memory = agentcore.CfnMemory(self, "Memory", name="mdr_spike_mem", event_expiry_duration=7,
                                     description="MDR spike short-term memory, no strategies")

        for key, value in {"UserPoolId": pool.user_pool_id, "ClientId": client.user_pool_client_id,
                           "GatewayUrl": gateway.attr_gateway_url, "GatewayArn": gateway.attr_gateway_arn,
                           "PolicyEngineId": engine.attr_policy_engine_id, "RuntimeArn": runtime.attr_agent_runtime_arn,
                           "MemoryId": memory.attr_memory_id}.items():
            CfnOutput(self, key, value=value)
