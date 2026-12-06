"""Tool Lambdas and IAM roles (task 13.9; Requirements 8.6, 8.7)."""

from __future__ import annotations

import json

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.stacks.bootstrap_stack import BootstrapStack

TARGETS = {"mdr-read-tools": "tools.read.handler.lambda_handler",
           "mdr-change-tools": "tools.change.handler.lambda_handler",
           "mdr-destructive-tools": "tools.destructive.handler.lambda_handler"}
WRITE_PREFIXES = ("Create", "Put", "Update", "Delete", "Enable", "Disable", "Subscribe", "Publish", "Start",
                  "BatchWrite", "Batch")


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Template:
    app = cdk.App(outdir=str(tmp_path_factory.mktemp("cdk.out")), context={"aws:cdk:bundling-stacks": []})
    return Template.from_stack(BootstrapStack(app, "MDR-Deploy-Wizard"))


def _fns(t):
    return {f["Properties"]["FunctionName"]: f["Properties"] for f in t.find_resources("AWS::Lambda::Function").values()
            if f["Properties"].get("FunctionName") in TARGETS}


def _role_id(fn):
    return fn["Role"]["Fn::GetAtt"][0]


def _actions(t, role_id):
    out = set()
    for p in t.find_resources("AWS::IAM::Policy").values():
        if {"Ref": role_id} not in p["Properties"]["Roles"]:
            continue
        for st in p["Properties"]["PolicyDocument"]["Statement"]:
            acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
            out |= set(acts)
    return out


def test_three_functions_three_roles(template) -> None:
    fns = _fns(template)
    assert {n: f["Handler"] for n, f in fns.items()} == TARGETS
    assert len({_role_id(f) for f in fns.values()}) == 3
    for name, f in fns.items():
        env = f["Environment"]["Variables"]
        assert env["MDR_TOOL_TARGET"] == name and env["CREDENTIAL_MODE"] == "default"
        assert env["STATE_BACKEND"] == "dynamodb" and env["LOCAL_MODE"] == "false"
        assert "MDR_TOOL_ACCOUNT_ID" in env and "ALLOWED_REGIONS" in env


def test_no_assume_role_and_no_wildcard_actions(template) -> None:
    for f in _fns(template).values():
        acts = _actions(template, _role_id(f))
        assert "sts:AssumeRole" not in acts
        assert not any(a == "*" or a.endswith(":*") for a in acts), acts


def test_read_role_has_no_writes(template) -> None:
    acts = _actions(template, _role_id(_fns(template)["mdr-read-tools"]))
    writes = [a for a in acts if a.split(":")[1].startswith(WRITE_PREFIXES)
              and a not in ("dynamodb:BatchGetItem",)]
    assert not writes, writes


def test_destructive_role_has_no_create_and_change_has_no_delete(template) -> None:
    fns = _fns(template)
    destructive = _actions(template, _role_id(fns["mdr-destructive-tools"]))
    change = _actions(template, _role_id(fns["mdr-change-tools"]))
    assert not [a for a in destructive if ":Create" in a or ":Put" in a and not a.startswith("dynamodb:")]
    assert "cloudformation:DeleteStack" in destructive and "cloudformation:DeleteStack" not in change
    assert not [a for a in change if a.split(":")[1].startswith("Delete") and not a.startswith("dynamodb:")]
    assert not [a for a in change if a.startswith("cloudformation:")]


def test_destructive_scoped_to_mdr_stacks(template) -> None:
    role = _role_id(_fns(template)["mdr-destructive-tools"])
    for p in template.find_resources("AWS::IAM::Policy").values():
        if {"Ref": role} not in p["Properties"]["Roles"]:
            continue
        for st in p["Properties"]["PolicyDocument"]["Statement"]:
            acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
            if "cloudformation:DeleteStack" in acts:
                text = json.dumps(st["Resource"])
                for name in ("mdr-asr-orchestrator", "mdr-routing", "mdr-foundation", "MDR-CrossAccount-Role"):
                    assert f"stack/{name}/*" in text
                assert '"*"' not in text
