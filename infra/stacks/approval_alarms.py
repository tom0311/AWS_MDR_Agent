"""Audit alarms for the approval routes (task 20.5, design §13 residual risk).

The API Lambda writes approval audit records (``tools.audit`` → logger ``mdr.audit``) to its
own log group. Two metric filters and alarms:

* ``OriginMismatch``: an approval was approved from a different client (source IP or
  User-Agent) than the one that created it (``"originMismatch"`` appears only when true).
* ``ApprovalBurst``: more than ``burst_threshold`` approvals in 5 minutes. Metric filters cannot
  group by ``approvedBy`` on these log lines, so this counts all approvals; per-approver
  analysis is a Logs Insights query on the alarm.

Alarms have no actions here; subscribe them to the operations topic when one exists.
"""

from __future__ import annotations

from aws_cdk import Duration
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_logs as logs
from constructs import Construct

NAMESPACE = "MDR/Approvals"
DEFAULT_BURST_THRESHOLD = 20


class ApprovalAuditAlarms(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, log_group: logs.ILogGroup,
                 burst_threshold: int = DEFAULT_BURST_THRESHOLD) -> None:
        super().__init__(scope, construct_id)
        self.alarms: dict[str, cloudwatch.Alarm] = {}
        for name, pattern, threshold, description in (
            ("OriginMismatch", '"originMismatch"', 1,
             "Approval approved from a different client than the one that created it"),
            ("ApprovalBurst", '"approval_approved"', burst_threshold + 1,
             f"More than {burst_threshold} approvals in 5 minutes"),
        ):
            logs.MetricFilter(self, f"{name}Filter", log_group=log_group, metric_namespace=NAMESPACE,
                              metric_name=name, filter_pattern=logs.FilterPattern.literal(pattern),
                              metric_value="1", default_value=0)
            metric = cloudwatch.Metric(namespace=NAMESPACE, metric_name=name, statistic="Sum",
                                       period=Duration.minutes(5))
            self.alarms[name] = cloudwatch.Alarm(
                self, f"{name}Alarm", metric=metric, threshold=threshold, evaluation_periods=1,
                comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING, alarm_description=description)
