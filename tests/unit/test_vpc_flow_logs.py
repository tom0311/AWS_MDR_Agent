"""VPC Flow Logs post-configuration (task 6.6; Requirement 2.6). moto ec2/logs/iam."""

from __future__ import annotations

import json

import boto3

from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.services.deploy import FLOW_LOG_GROUP, FLOW_LOG_ROLE, ensure_vpc_flow_logs

TRUST = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole",
                                                            "Principal": {"Service": "vpc-flow-logs.amazonaws.com"}}]})


def _prereqs():
    boto3.client("logs").create_log_group(logGroupName=FLOW_LOG_GROUP)
    return boto3.client("iam").create_role(RoleName=FLOW_LOG_ROLE, AssumeRolePolicyDocument=TRUST)["Role"]["Arn"]


def test_creates_only_missing(moto_aws) -> None:
    ec2 = boto3.client("ec2")
    role = _prereqs()
    vpcs = [ec2.create_vpc(CidrBlock=f"10.{i}.0.0/16")["Vpc"]["VpcId"] for i in range(2)]
    default = [v["VpcId"] for v in ec2.describe_vpcs()["Vpcs"] if v["VpcId"] not in vpcs]
    ec2.create_flow_logs(ResourceIds=[vpcs[0]], ResourceType="VPC", TrafficType="ALL", LogGroupName=FLOW_LOG_GROUP,
                         DeliverLogsPermissionArn=role)
    summary = ensure_vpc_flow_logs(AwsClientFactory())
    assert sorted(summary["created"]) == sorted([vpcs[1], *default])
    assert summary["skipped"] == [vpcs[0]]
    # Second run creates nothing.
    again = ensure_vpc_flow_logs(AwsClientFactory())
    assert again["created"] == [] and sorted(again["skipped"]) == sorted([*vpcs, *default])


def test_missing_log_group_creates_nothing(moto_aws) -> None:
    boto3.client("iam").create_role(RoleName=FLOW_LOG_ROLE, AssumeRolePolicyDocument=TRUST)
    summary = ensure_vpc_flow_logs(AwsClientFactory())
    assert summary["reason"] == "log_group_missing" and summary["created"] == []
    assert boto3.client("ec2").describe_flow_logs()["FlowLogs"] == []


def test_missing_role_creates_nothing(moto_aws) -> None:
    boto3.client("logs").create_log_group(logGroupName=FLOW_LOG_GROUP)
    summary = ensure_vpc_flow_logs(AwsClientFactory())
    assert summary["reason"] == "role_missing"
    assert boto3.client("ec2").describe_flow_logs()["FlowLogs"] == []


def test_prefix_match_is_not_enough(moto_aws) -> None:
    boto3.client("logs").create_log_group(logGroupName=FLOW_LOG_GROUP + "-other")
    boto3.client("iam").create_role(RoleName=FLOW_LOG_ROLE, AssumeRolePolicyDocument=TRUST)
    assert ensure_vpc_flow_logs(AwsClientFactory())["reason"] == "log_group_missing"
