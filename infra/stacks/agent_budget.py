"""Monthly AWS Budgets alarm on Bedrock model cost (task 17.9, Req 10.12, design §12 D2).

The per-user/per-turn limits in ``agent/limits.py`` cap usage; this budget is the cost
backstop. Notifications go to an SNS topic encrypted with a customer managed key; topic and
key policies allow only ``budgets.amazonaws.com`` from this account to publish. An email
subscription is added when the ``budgetAlertEmail`` context is set.

Cost filter: Anthropic models on Bedrock are billed under per-model service names such as
"Claude Sonnet 4.6 (Amazon Bedrock Edition)". The defaults below must be checked against
Cost Explorer (``ce get-dimension-values --dimension SERVICE``) in the target account and can
be overridden with the ``budgetServices`` context (comma separated).
"""

from __future__ import annotations

from aws_cdk import Stack
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_iam as iam
from aws_cdk import aws_kms as kms
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subs
from constructs import Construct

DEFAULT_MONTHLY_USD = 1000  # user decision
DEFAULT_SERVICES = ("Amazon Bedrock", "Claude Sonnet 4.6 (Amazon Bedrock Edition)")
ACTUAL_THRESHOLD_PERCENT = 80
FORECAST_THRESHOLD_PERCENT = 100


class AgentBudget(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, monthly_usd: float = DEFAULT_MONTHLY_USD,
                 services: tuple[str, ...] | list[str] = DEFAULT_SERVICES, alert_email: str | None = None) -> None:
        super().__init__(scope, construct_id)
        if monthly_usd <= 0:
            raise ValueError("monthly_usd must be positive")
        services = [s.strip() for s in services if s and s.strip()]
        if not services:
            raise ValueError("at least one service name is required")
        account = Stack.of(self).account

        # Customer managed key: the AWS managed SNS key cannot grant Budgets kms:GenerateDataKey,
        # so Budgets could not publish to a topic encrypted with it.
        key = kms.Key(self, "AlertsKey", enable_key_rotation=True,
                      description="MDR agent budget alert topic encryption")
        key.add_to_resource_policy(iam.PolicyStatement(
            actions=["kms:GenerateDataKey*", "kms:Decrypt"], resources=["*"],
            principals=[iam.ServicePrincipal("budgets.amazonaws.com")],
            conditions={"StringEquals": {"aws:SourceAccount": account}}))
        self.topic = sns.Topic(self, "Alerts", display_name="MDR agent Bedrock budget alerts", master_key=key)
        self.topic.add_to_resource_policy(iam.PolicyStatement(
            actions=["sns:Publish"], resources=[self.topic.topic_arn],
            principals=[iam.ServicePrincipal("budgets.amazonaws.com")],
            conditions={"StringEquals": {"aws:SourceAccount": account}}))
        if alert_email:
            self.topic.add_subscription(subs.EmailSubscription(alert_email))

        def notification(kind: str, percent: int) -> budgets.CfnBudget.NotificationWithSubscribersProperty:
            return budgets.CfnBudget.NotificationWithSubscribersProperty(
                notification=budgets.CfnBudget.NotificationProperty(
                    notification_type=kind, comparison_operator="GREATER_THAN", threshold=percent,
                    threshold_type="PERCENTAGE"),
                subscribers=[budgets.CfnBudget.SubscriberProperty(subscription_type="SNS",
                                                                  address=self.topic.topic_arn)])

        self.budget = budgets.CfnBudget(
            self, "Budget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_name="mdr-agent-bedrock-monthly", budget_type="COST", time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(amount=monthly_usd, unit="USD"),
                cost_filters={"Service": services}),
            notifications_with_subscribers=[notification("ACTUAL", ACTUAL_THRESHOLD_PERCENT),
                                            notification("FORECASTED", FORECAST_THRESHOLD_PERCENT)])
        self.budget.node.add_dependency(self.topic)
