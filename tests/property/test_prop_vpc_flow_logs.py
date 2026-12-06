"""Property 7: VPC Flow Logs 只补缺 (task 6.7).

Validates: Requirements 2.6
"""

from __future__ import annotations

import json
import os

import boto3
from hypothesis import given, settings
from hypothesis import strategies as st
from moto import mock_aws

from mdr_core.aws.client_factory import AwsClientFactory
from mdr_core.services.deploy import FLOW_LOG_GROUP, FLOW_LOG_ROLE, ensure_vpc_flow_logs

_AWS = {"AWS_DEFAULT_REGION": "us-east-1", "AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing"}
TRUST = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sts:AssumeRole",
                                                            "Principal": {"Service": "vpc-flow-logs.amazonaws.com"}}]})


class CountingFactory(AwsClientFactory):
    def __init__(self):
        super().__init__()
        self.created: list[str] = []

    def client(self, service, **kw):
        c = super().client(service, **kw)
        if service == "ec2":
            original = c.create_flow_logs

            def counted(**kwargs):
                self.created.extend(kwargs["ResourceIds"])
                return original(**kwargs)

            c.create_flow_logs = counted
        return c


@settings(max_examples=40, deadline=None)
@given(n_vpcs=st.integers(min_value=0, max_value=4), covered_mask=st.integers(min_value=0, max_value=31),
       has_group=st.booleans(), has_role=st.booleans())
def test_creates_exactly_for_uncovered(n_vpcs, covered_mask, has_group, has_role) -> None:
    saved = {k: os.environ.get(k) for k in _AWS}
    os.environ.update(_AWS)
    try:
        with mock_aws():
            ec2 = boto3.client("ec2")
            logs, iam = boto3.client("logs"), boto3.client("iam")
            role_arn = None
            if has_group:
                logs.create_log_group(logGroupName=FLOW_LOG_GROUP)
            if has_role:
                role_arn = iam.create_role(RoleName=FLOW_LOG_ROLE, AssumeRolePolicyDocument=TRUST)["Role"]["Arn"]
            for i in range(n_vpcs):
                ec2.create_vpc(CidrBlock=f"10.{i}.0.0/16")
            all_vpcs = [v["VpcId"] for v in ec2.describe_vpcs()["Vpcs"]]
            covered = {v for i, v in enumerate(all_vpcs) if covered_mask >> i & 1}
            for vpc_id in covered:
                ec2.create_flow_logs(ResourceIds=[vpc_id], ResourceType="VPC", TrafficType="ALL",
                                     LogGroupName="/pre-existing",
                                     DeliverLogsPermissionArn="arn:aws:iam::123456789012:role/x")

            factory = CountingFactory()
            ensure_vpc_flow_logs(factory)

            if has_group and has_role:
                assert sorted(factory.created) == sorted(set(all_vpcs) - covered)
            else:
                assert factory.created == []
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
