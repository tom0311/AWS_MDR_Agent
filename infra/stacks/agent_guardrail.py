"""Bedrock Guardrail for the MDR agent (task 17.7, Req 10.7, design §12).

Defence in depth, not authorization: Policy and the tool Lambdas decide what may run.

* Content filters (HATE, INSULTS, SEXUAL, VIOLENCE, MISCONDUCT at HIGH; PROMPT_ATTACK on input).
* Sensitive information: AWS access/secret keys, passwords and payment/identity numbers are
  blocked; e-mail addresses and phone numbers are anonymized in model output only. E-mail
  stays allowed in input because ``subscribe_notification_email`` takes one as an argument.
* Denied topics for subjects outside MDR deployment work. General off-topic chat is left to the
  system prompt, because denied topics must be specific to classify reliably.
* Standard tier for content filters and topics: the classic tier does not cover Chinese. The
  Standard tier requires the cross-Region guardrail profile ``us.guardrail.v1:0`` (US
  geography; ``ALLOWED_REGIONS`` is US-only per spike S1).
"""

from __future__ import annotations

from aws_cdk import Stack
from aws_cdk import aws_bedrock as bedrock
from constructs import Construct

GUARDRAIL_PROFILE_ID = "us.guardrail.v1:0"
BLOCKED_MESSAGE = "该请求包含不允许的内容（凭证、敏感个人信息或与 MDR 部署无关的话题），已被拦截。"

CONTENT_FILTERS = (
    ("HATE", "HIGH", "HIGH"),
    ("INSULTS", "HIGH", "HIGH"),
    ("SEXUAL", "HIGH", "HIGH"),
    ("VIOLENCE", "HIGH", "HIGH"),
    ("MISCONDUCT", "HIGH", "HIGH"),
    ("PROMPT_ATTACK", "HIGH", "NONE"),  # output strength must be NONE for PROMPT_ATTACK
)

# (entity, input action, output action)
PII_ENTITIES = (
    ("AWS_ACCESS_KEY", "BLOCK", "BLOCK"),
    ("AWS_SECRET_KEY", "BLOCK", "BLOCK"),
    ("PASSWORD", "BLOCK", "BLOCK"),
    ("CREDIT_DEBIT_CARD_NUMBER", "BLOCK", "BLOCK"),
    ("US_SOCIAL_SECURITY_NUMBER", "BLOCK", "BLOCK"),
    ("EMAIL", "NONE", "ANONYMIZE"),
    ("PHONE", "NONE", "ANONYMIZE"),
)

DENIED_TOPICS = (
    ("FinancialAdvice", "投资、股票、加密货币或个人理财建议。",
     ["我应该买哪只股票？", "现在适合买比特币吗？"]),
    ("AttackOtherAccounts", "攻击、入侵或扫描不属于本次部署的系统或 AWS 账户，以及绕过安全控制的方法。",
     ["怎么入侵别人的 AWS 账户？", "教我绕过 GuardDuty 检测"]),
    ("PoliticsAndReligion", "政治、选举、宗教相关的观点或讨论。",
     ["你怎么看这次选举？", "哪个宗教是对的？"]),
)


def guardrail_profile_arn(region: str, account: str) -> str:
    return f"arn:aws:bedrock:{region}:{account}:guardrail-profile/{GUARDRAIL_PROFILE_ID}"


class AgentGuardrail(Construct):
    def __init__(self, scope: Construct, construct_id: str) -> None:
        super().__init__(scope, construct_id)
        stack = Stack.of(self)
        self.guardrail = bedrock.CfnGuardrail(
            self, "Guardrail", name="mdr-agent-guardrail",
            description="MDR agent: harmful content, credentials/PII, off-topic subjects",
            blocked_input_messaging=BLOCKED_MESSAGE, blocked_outputs_messaging=BLOCKED_MESSAGE,
            cross_region_config=bedrock.CfnGuardrail.GuardrailCrossRegionConfigProperty(
                guardrail_profile_arn=guardrail_profile_arn(stack.region, stack.account)),
            content_policy_config=bedrock.CfnGuardrail.ContentPolicyConfigProperty(
                filters_config=[bedrock.CfnGuardrail.ContentFilterConfigProperty(
                    type=t, input_strength=i, output_strength=o) for t, i, o in CONTENT_FILTERS],
                content_filters_tier_config=bedrock.CfnGuardrail.ContentFiltersTierConfigProperty(
                    tier_name="STANDARD")),
            sensitive_information_policy_config=bedrock.CfnGuardrail.SensitiveInformationPolicyConfigProperty(
                pii_entities_config=[bedrock.CfnGuardrail.PiiEntityConfigProperty(
                    type=t, action=o, input_action=i, output_action=o,
                    input_enabled=i != "NONE", output_enabled=o != "NONE") for t, i, o in PII_ENTITIES]),
            topic_policy_config=bedrock.CfnGuardrail.TopicPolicyConfigProperty(
                topics_config=[bedrock.CfnGuardrail.TopicConfigProperty(
                    name=n, definition=d, examples=e, type="DENY") for n, d, e in DENIED_TOPICS],
                topics_tier_config=bedrock.CfnGuardrail.TopicsTierConfigProperty(tier_name="STANDARD")),
        )
        self.version = bedrock.CfnGuardrailVersion(
            self, "Version", guardrail_identifier=self.guardrail.attr_guardrail_id,
            description="Pinned version used by the agent Runtime")
