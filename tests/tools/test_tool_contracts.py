"""Contract tests for every tool in the catalog (task 13.12)."""

from __future__ import annotations

import copy
import importlib

import pytest
from botocore.exceptions import ClientError

from mdr_core.contract.validation import first_error
from mdr_core.errors import ConflictError
from tests.property.tool_samples import VALID
from tools.catalog import CATALOG, HANDLER_MODULES

from .tool_helpers import ALLOW, DEP, call, tool_runtime

SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
NAMES = sorted(CATALOG)
WRONG = {"string": 123, "object": "x", "boolean": "true", "array": "x", "integer": "x"}
INJECTIONS = ["arn:aws:iam::999999999999:role/Admin", "https://evil.example.com/x", "$(curl evil)"]


@pytest.fixture
def rt(tmp_path):
    return tool_runtime(tmp_path)


class Spy:
    def __init__(self, result=None, exc=None):
        self.calls, self.result, self.exc = [], result if result is not None else {"marker": True}, exc

    def __call__(self, args, rt, ctx):
        self.calls.append(args)
        if self.exc is not None:
            raise self.exc
        return self.result


def patch(monkeypatch, name, **kw) -> Spy:
    spy = Spy(**kw)
    monkeypatch.setattr(importlib.import_module(HANDLER_MODULES[CATALOG[name].risk]), name, spy)
    return spy


def code(res):
    assert res["ok"] is False
    return res["error"]["code"]


def invalid_cases(name):
    """(case id, args, expected code) for every invalid input derived from the valid sample."""
    valid, schema = VALID[name], CATALOG[name].input_schema
    out = []
    extra = copy.deepcopy(valid)
    extra["roleArn"] = "x"
    out.append(("extra_field", extra, {"VALIDATION_FAILED"}))
    for field in schema["required"]:
        a = copy.deepcopy(valid)
        del a[field]
        out.append((f"missing_{field}", a, {"VALIDATION_FAILED"}))
    for field, prop in schema["properties"].items():
        a = copy.deepcopy(valid)
        a[field] = WRONG[prop["type"]]
        out.append((f"wrong_type_{field}", a, {"VALIDATION_FAILED"}))
    for bad in (None, [], "x", 42):
        out.append((f"not_object_{type(bad).__name__}", bad, {"VALIDATION_FAILED"}))
    for i, inj in enumerate(INJECTIONS):
        for field, prop in schema["properties"].items():
            if prop["type"] == "string" and not prop.get("enum") and field != "deploymentId":
                a = copy.deepcopy(valid)
                a[field] = inj
                out.append((f"inject{i}_{field}", a, {"VALIDATION_FAILED"}))
        a = copy.deepcopy(valid)
        a["deploymentId"] = inj
        out.append((f"inject{i}_deploymentId", a, {"VALIDATION_FAILED"}))
    foreign = copy.deepcopy(valid)
    foreign["deploymentId"] = "deploy-999999999999-us-east-1"
    out.append(("foreign_account", foreign, {"UNAUTHORIZED"}))
    for region, exp in (("eu-central-1", "UNAUTHORIZED"), ("cn-north-1", "VALIDATION_FAILED")):
        a = copy.deepcopy(valid)
        a["deploymentId"] = f"deploy-123456789012-{region}"
        if "region" in a:
            a["region"] = region
        out.append((f"region_{region}", a, {exp, "VALIDATION_FAILED"} if "region" in a else {exp}))
    return out


CASES = [pytest.param(n, a, e, id=f"{n}-{cid}") for n in NAMES for cid, a, e in invalid_cases(n)]


def test_catalog_has_21_tools_and_samples():
    assert len(CATALOG) == 23 and set(VALID) == set(CATALOG)


@pytest.mark.parametrize("name", NAMES)
def test_valid_input_reaches_handler(name, rt, monkeypatch):
    spy = patch(monkeypatch, name, result={"marker": True})
    res = call(name, copy.deepcopy(VALID[name]), rt, approvals=ALLOW)
    assert res == {"ok": True, "result": {"marker": True}}
    assert spy.calls == [VALID[name]]


@pytest.mark.parametrize(("name", "args", "expected"), CASES)
def test_invalid_input_rejected_before_handler(name, args, expected, rt, monkeypatch):
    spy = patch(monkeypatch, name)
    res = call(name, args, rt, approvals=ALLOW)
    assert code(res) in expected
    assert spy.calls == []


@pytest.mark.parametrize("name", NAMES)
def test_conflict_error_maps_to_conflict(name, rt, monkeypatch):
    patch(monkeypatch, name, exc=ConflictError("busy"))
    res = call(name, copy.deepcopy(VALID[name]), rt, approvals=ALLOW)
    assert code(res) == "CONFLICT" and res["status"] == 409


@pytest.mark.parametrize("name", NAMES)
def test_client_error_maps_to_aws_call_failed(name, rt, monkeypatch):
    exc = ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}}, "DescribeStacks")
    patch(monkeypatch, name, exc=exc)
    res = call(name, copy.deepcopy(VALID[name]), rt, approvals=ALLOW)
    assert code(res) == "AWS_CALL_FAILED"
    assert res["error"]["details"]["awsErrorCode"] == "AccessDenied"


@pytest.mark.parametrize("name", NAMES)
def test_unexpected_error_is_internal_and_redacted(name, rt, monkeypatch):
    patch(monkeypatch, name, exc=RuntimeError(f"boom {SECRET}"))
    res = call(name, copy.deepcopy(VALID[name]), rt, approvals=ALLOW)
    assert code(res) == "INTERNAL_ERROR"
    assert SECRET not in repr(res)


def sample_for(schema):
    """Smallest instance satisfying the (subset) output schema."""
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    t = t[0] if isinstance(t, list) else t
    if t == "object":
        return {k: sample_for(schema["properties"][k]) for k in schema.get("required", [])}
    if t == "array":
        return []
    return {"string": "x", "boolean": True, "integer": 1, "number": 1, "null": None}.get(t, {})


@pytest.mark.parametrize("name", NAMES)
def test_successful_result_matches_output_schema(name, rt, monkeypatch):
    schema = CATALOG[name].output_schema
    patch(monkeypatch, name, result=sample_for(schema))
    res = call(name, copy.deepcopy(VALID[name]), rt, approvals=ALLOW)
    assert res["ok"] is True
    assert first_error(res["result"], schema) is None


@pytest.mark.parametrize("name", NAMES)
def test_output_schema_rejects_non_object(name):
    assert first_error("x", CATALOG[name].output_schema) is not None


@pytest.mark.parametrize("name", NAMES)
def test_default_deny_all_approvals(name, rt, monkeypatch):
    spy = patch(monkeypatch, name)
    res = call(name, copy.deepcopy(VALID[name]), rt)
    if CATALOG[name].risk == "READ":
        assert res["ok"] is True and len(spy.calls) == 1
    else:
        assert code(res) == "UNAUTHORIZED"
        assert spy.calls == []


def test_valid_deployment_id_constant():
    assert all(VALID[n]["deploymentId"] == DEP for n in NAMES)
