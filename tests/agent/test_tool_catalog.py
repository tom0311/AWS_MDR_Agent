from agent.gateway.tool_catalog import normalize_stage, stage_from_env, tool_risk, visible_tools
from tools.catalog import CATALOG, TARGETS


def q(tool):
    return f"{TARGETS[CATALOG[tool].risk]}___{tool}"


ALL = [{"name": q(t)} for t in CATALOG]


def risks(stage, tools=ALL):
    return {CATALOG[t["name"].split("___")[1]].risk for t in visible_tools(stage, tools)}


def test_stage_matrix():
    assert risks("SHADOW") == {"READ"}
    assert risks("APPROVED_CHANGE") == {"READ", "CHANGE"}
    assert risks("FULL_PHASE_DEPLOYMENT") == {"READ", "CHANGE"}
    assert risks("DESTRUCTIVE_OPERATIONS") == {"READ", "CHANGE", "DESTRUCTIVE"}


def test_generate_delivery_report_is_read():
    assert q("generate_delivery_report") == "mdr-read-tools___generate_delivery_report"
    assert visible_tools("SHADOW", [{"name": q("generate_delivery_report")}])


def test_fail_closed():
    bad = ["", "check_prerequisites", "mdr-read-tools___nope", "mdr-change-tools___check_prerequisites",
           "mdr-read-tools___deploy_phase", "a___b___check_prerequisites", None, 5]
    assert visible_tools("DESTRUCTIVE_OPERATIONS", [{"name": n} for n in bad] + bad) == []
    assert visible_tools("bogus", ALL) == []
    assert visible_tools(None, ALL) == []
    assert tool_risk("mdr-read-tools___check_prerequisites") == "READ"


def test_stage_from_env():
    assert stage_from_env({}) == "SHADOW"
    assert stage_from_env({"MDR_AGENT_STAGE": "approved_change"}) == "APPROVED_CHANGE"
    assert stage_from_env({"MDR_AGENT_STAGE": "Destructive_Operations"}) == "DESTRUCTIVE_OPERATIONS"
    assert stage_from_env({"MDR_AGENT_STAGE": "nonsense"}) == "SHADOW"
    assert normalize_stage("shadow") == "SHADOW"
