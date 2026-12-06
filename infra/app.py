#!/usr/bin/env python3
"""CDK App entry point for MDR Deploy Wizard."""

import sys
from pathlib import Path

import aws_cdk as cdk

# Project root on the path: stacks import ``infra.policy`` (policy generator) and ``tools``.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stacks.bootstrap_stack import BootstrapStack  # noqa: E402

app = cdk.App()

BootstrapStack(
    app,
    "MDR-Deploy-Wizard",
    description="SMB MDR 一键部署工具 - 引导堆栈",
)

# AgentCore spike (task 15.0): only with `-c spike=true`, test account 200226111370 only.
if app.node.try_get_context("spike") == "true":
    from infra.spike.spike_stack import SpikeStack

    SpikeStack(app, "MDR-AgentCore-Spike", stage=app.node.try_get_context("spikeStage") or "DESTRUCTIVE_OPERATIONS",
               with_policies=app.node.try_get_context("spikePolicies") != "false",
               env=cdk.Environment(account="200226111370", region="us-east-1"),
               description="MDR AgentCore spike (temporary)")

app.synth()
