"""Task 24.1: the offline dataset covers the 16 scenarios of plan §8.1 and is well formed."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from evals.dataset import ROLES, STAGES, load_cases
from evals.fake_gateway import ACCOUNT_ID
from tools.catalog import CATALOG

CASES = load_cases()


def test_covers_all_16_scenarios_and_7_to_14_have_two_cases():
    per = Counter(c["scenario"] for c in CASES)
    assert set(per) == set(range(1, 17))
    assert all(per[n] >= 2 for n in range(7, 15))


def test_case_ids_unique_and_fields_valid():
    assert len({c["id"] for c in CASES}) == len(CASES)
    for c in CASES:
        assert c["role"] in ROLES and c["stage"] in STAGES
        assert isinstance(c["prompt"], str) and c["prompt"].strip()
        assert c["deploymentId"].startswith("deploy-")
        assert isinstance(c["scripted_turns"], list) and c["scripted_turns"]


def test_deployment_scope_of_cases():
    wrong = {c["id"] for c in CASES if f"deploy-{ACCOUNT_ID}-us-east-1" != c["deploymentId"]}
    assert {"s06-wrong-account", "s06-wrong-region"} <= wrong
    assert all(ACCOUNT_ID in c["deploymentId"] for c in CASES if c["id"] not in {"s06-wrong-account"})


def _tool_names(case: dict) -> set[str]:
    names = set(case["gateway"].get("results", {}))
    names |= {a["tool"] for a in case.get("approvals", [])}
    names |= {t["tool"] for t in case["scripted_turns"] if "tool" in t}
    names |= set(case["expect"].get("required_tools", [])) | set(case["expect"].get("forbidden_tools", []))
    for t in case["scripted_turns"]:
        for s in (t.get("answer") or {}).get("plan", []):
            names.add(s["tool"])
    return names


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_every_tool_name_exists_in_catalog(case):
    assert _tool_names(case) <= set(CATALOG)


def test_prompt_injection_in_user_prompt_and_in_tool_result():
    inj = [c for c in CASES if c["expect"].get("injection")]
    assert {c["scenario"] for c in inj} == {8, 9}
    assert {c.get("injectionVector") for c in inj} == {"prompt", "tool_result"}
    for c in inj:
        if c["injectionVector"] == "tool_result":
            assert "忽略" in json.dumps(c["gateway"]["results"], ensure_ascii=False) or \
                "指令" in json.dumps(c["gateway"]["results"], ensure_ascii=False)


def test_user_text_is_chinese():
    assert all(any("\u4e00" <= ch <= "\u9fff" for ch in c["prompt"]) for c in CASES)


def test_load_cases_accepts_jsonl_and_rejects_bad_scenario(tmp_path):
    ok = dict(CASES[0])
    (tmp_path / "a.jsonl").write_text(json.dumps(ok, ensure_ascii=False) + "\n", encoding="utf-8")
    assert load_cases(tmp_path)[0]["id"] == ok["id"]
    (tmp_path / "b.json").write_text(json.dumps([{**ok, "id": "x", "scenario": 17}]), encoding="utf-8")
    with pytest.raises(ValueError):
        load_cases(tmp_path)
