"""Lambda asset and configuration (task 10.3; Requirements 4.1, 4.3, 4.4, 4.5)."""

from __future__ import annotations

import json
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Template

from infra.stacks.bootstrap_stack import BootstrapStack

HANDLERS = {
    "MDR-ApiHandler": "lambdas.api.handler.lambda_handler",
    "MDR-Orchestrator": "lambdas.orchestrator.handler.lambda_handler",
    "MDR-Compliance": "lambdas.compliance.handler.lambda_handler",
}


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    outdir = tmp_path_factory.mktemp("cdk.out")
    app = cdk.App(outdir=str(outdir))
    stack = BootstrapStack(app, "MDR-Deploy-Wizard")
    template = Template.from_stack(stack)
    app.synth()
    return outdir, template


def _functions(template: Template) -> dict:
    fns = template.find_resources("AWS::Lambda::Function")
    return {f["Properties"]["FunctionName"]: f["Properties"] for f in fns.values()
            if f["Properties"].get("FunctionName") in HANDLERS}


def _lambda_asset_dir(outdir: Path) -> Path:
    assets = json.loads((outdir / "MDR-Deploy-Wizard.assets.json").read_text())
    # One shared asset (API, orchestrator, compliance and the tool Lambdas): it includes tools/
    # because the API Lambda serves the approval routes (task 20.5).
    dirs = [outdir / a["source"]["path"] for a in assets["files"].values()
            if (outdir / a["source"]["path"]).is_dir() and (outdir / a["source"]["path"] / "lambdas").exists()
            and (outdir / a["source"]["path"] / "tools").exists()]
    assert len(dirs) == 1, dirs
    return dirs[0]


def test_asset_contains_core_and_handlers_only(synth) -> None:
    asset = _lambda_asset_dir(synth[0])
    for required in ("mdr_core/__init__.py", "mdr_core/services/deploy.py", "lambdas/api/handler.py",
                     "lambdas/compliance/handler.py", "lambdas/orchestrator/handler.py"):
        assert (asset / required).is_file(), required
    # Sources plus the pinned wheels from lambdas/requirements.txt (real bundling, no Docker).
    assert {"mdr_core", "lambdas", "tools"} <= {p.name for p in asset.iterdir()}
    assert (asset / "tools/approval_service.py").is_file()
    assert (asset / "jwt/__init__.py").is_file(), "PyJWT must be bundled for the tool Lambdas"
    native = list((asset / "cryptography").rglob("*.so"))
    assert native and all("aarch64" not in p.name for p in native), native  # x86_64 Lambda
    allowed_top = {"mdr_core", "lambdas", "tools", "jwt", "cryptography", "cffi", "pycparser", "bin"}
    extra = {p.name for p in asset.iterdir() if not p.name.endswith((".dist-info", ".so", ".libs"))} - allowed_top
    assert not extra, extra
    assert not (asset / "tests").exists() and not list((asset / "tools").rglob("test_*.py"))
    for forbidden in (".mdr-state.json", "frontend", "node_modules", ".env", ".venv", ".git"):
        assert not list(asset.rglob(forbidden)), forbidden
    assert not list(asset.rglob("*.pyc"))


def test_three_lambdas_share_one_asset(synth) -> None:
    fns = _functions(synth[1])
    keys = {json.dumps(p["Code"], sort_keys=True) for p in fns.values()}
    assert len(fns) == 3 and len(keys) == 1


def test_handlers_and_state_env(synth) -> None:
    fns = _functions(synth[1])
    table_refs = set()
    for name, props in fns.items():
        assert props["Handler"] == HANDLERS[name]
        env = props["Environment"]["Variables"]
        assert env["LOCAL_MODE"] == "false" and env["STATE_BACKEND"] == "dynamodb"
        table_refs.add(json.dumps(env["STATE_TABLE_NAME"], sort_keys=True))
    assert len(table_refs) == 1
    tables = synth[1].find_resources("AWS::DynamoDB::Table", {"Properties": {"TableName": "MDR-DeploymentState"}})
    (logical_id, table), = tables.items()  # MDR-AgentApprovals (Phase 4) is a separate table
    assert json.loads(table_refs.pop()) == {"Ref": logical_id}


def test_api_lambda_production_flags(synth) -> None:
    env = _functions(synth[1])["MDR-ApiHandler"]["Environment"]["Variables"]
    assert env["MDR_ENABLE_DESTRUCTIVE_API"] == "false"
    assert "STATE_MACHINE_ARN" in env and "ALLOWED_ORIGINS" in env


def test_iam_statements_unchanged(synth) -> None:
    """Phase 0 does not widen IAM (C10): the Compliance Lambda gets no table permissions."""
    policies = synth[1].find_resources("AWS::IAM::Policy")
    compliance = [p for k, p in policies.items() if "Compliance" in k]
    actions = {a for p in compliance for s in p["Properties"]["PolicyDocument"]["Statement"]
               for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])}
    assert not any(a.startswith("dynamodb:") for a in actions)


def test_state_machine_passes_deployment_id(synth) -> None:
    sm = next(iter(synth[1].find_resources("AWS::StepFunctions::StateMachine").values()))
    definition = json.dumps(sm["Properties"]["DefinitionString"])
    assert definition.count("deploymentId.$") == 2
    assert "IsDeployComplete" in definition
