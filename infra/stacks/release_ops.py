"""Release phase parameter, mismatch alarm and operations dashboard (task 24.4, design §15).

* SSM ``/mdr/release/current_release_phase`` (JSON, see ``agent/release.py``). CDK creates it
  as ``SHADOW``; afterwards only the release pipeline (``scripts/release/set_phase.py``) changes
  it. CloudFormation updates the parameter only when its template properties change, so later
  deployments do not reset a value written by the pipeline.
* The Runtime may only read it (``ssm:GetParameter`` on this parameter).
* ``StageMismatch`` alarm: the Runtime reports (EMF metric ``MDR/Release StageMismatch``) when
  the stored phase is invalid or differs from the deployed Gateway stage policies.
* Dashboard: release mismatch, approval audit alarms, tool / API Lambda errors and an audit
  Logs Insights view.
"""

from __future__ import annotations

import json

from aws_cdk import Duration
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_ssm as ssm
from constructs import Construct

from agent.release import METRIC_NAMESPACE, PARAMETER_NAME

INITIAL_STATE = {"current_release_phase": "SHADOW", "gates": {}}


class ReleaseOps(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, runtime_role: iam.IRole,
                 tool_functions: list[lambda_.IFunction], api_function: lambda_.IFunction,
                 api_log_group: logs.ILogGroup) -> None:
        super().__init__(scope, construct_id)
        self.parameter = ssm.StringParameter(
            self, "ReleasePhase", parameter_name=PARAMETER_NAME, string_value=json.dumps(INITIAL_STATE),
            description="MDR agent release phase and gate results; written only by the release pipeline")
        self.parameter.grant_read(runtime_role)

        mismatch = cloudwatch.Metric(namespace=METRIC_NAMESPACE, metric_name="StageMismatch", statistic="Sum",
                                     period=Duration.minutes(5))
        self.mismatch_alarm = cloudwatch.Alarm(
            self, "StageMismatchAlarm", metric=mismatch, threshold=1, evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            alarm_description="Stored release phase is invalid or differs from the deployed Gateway stage policies")

        def approvals(name: str) -> cloudwatch.Metric:
            return cloudwatch.Metric(namespace="MDR/Approvals", metric_name=name, statistic="Sum",
                                     period=Duration.minutes(5))

        dashboard = cloudwatch.Dashboard(self, "Dashboard", dashboard_name="MDR-Agent-Operations")
        dashboard.add_widgets(
            cloudwatch.GraphWidget(title="Release stage mismatch", left=[mismatch], width=8),
            cloudwatch.GraphWidget(title="Approvals", left=[approvals("ApprovalBurst"), approvals("OriginMismatch")],
                                   width=8),
            cloudwatch.GraphWidget(title="Tool Lambda errors",
                                   left=[fn.metric_errors(period=Duration.minutes(5)) for fn in tool_functions],
                                   width=8),
        )
        dashboard.add_widgets(
            cloudwatch.GraphWidget(title="Tool Lambda invocations",
                                   left=[fn.metric_invocations(period=Duration.minutes(5)) for fn in tool_functions],
                                   width=12),
            cloudwatch.GraphWidget(title="Approval API errors", left=[api_function.metric_errors(
                period=Duration.minutes(5))], width=12),
        )
        dashboard.add_widgets(cloudwatch.LogQueryWidget(
            title="Approval audit (last events)", log_group_names=[api_log_group.log_group_name], width=24,
            query_lines=["fields @timestamp, @message", "filter @message like /approval_/",
                         "sort @timestamp desc", "limit 50"]))
