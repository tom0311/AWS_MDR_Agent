"""P2 idempotent direct deployment (task 6.8; Requirements 2.1, 2.4, 2.10)."""

from __future__ import annotations

from mdr_core.services import deploy

from .p2_stubs import StubGuardDuty, StubSecurityHub
from .svc_helpers import DEP, FakeFactory, call, make_runtime

H = {"deploy_phase": deploy.deploy_phase}
FSBP = "arn:aws:securityhub:us-east-1::standards/aws-foundational-security-best-practices/v/1.0.0"
CIS = "arn:aws:securityhub:us-east-1::standards/cis-aws-foundations-benchmark/v/1.4.0"
PCI = "arn:aws:securityhub:us-east-1::standards/pci-dss/v/3.2.1"
PARAMS = {"guardduty_frequency": "15", "fsbp": "true", "cis": "true", "pci": "false"}


def run(tmp_path, gd, sh, params=PARAMS, dep=DEP):
    rt = make_runtime(tmp_path, aws=FakeFactory(guardduty=gd, securityhub=sh))
    return rt, call(rt, H, "POST", "/deploy/p2", {"deploymentId": dep, "params": params})


def actions(resp):
    return {c["component"]: c["action"] for c in resp.body["components"]}


def test_fresh_account_creates_everything(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub()
    rt, resp = run(tmp_path, gd, sh)
    assert resp.status == 200
    assert actions(resp) == {"guardduty": "created", "securityhub": "created", "standards": "updated"}
    assert gd.state() == ("det-new", "FIFTEEN_MINUTES")
    assert sh.enabled_batches == [[FSBP, CIS]]
    assert rt.repo.list_phase_statuses(DEP)["p2"] == "done"


def test_guardduty_exists_is_updated_not_created(tmp_path) -> None:
    gd, sh = StubGuardDuty(detector="det-1"), StubSecurityHub()
    _, resp = run(tmp_path, gd, sh)
    assert actions(resp)["guardduty"] == "updated"
    assert "create_detector" not in gd.calls and gd.frequency == "FIFTEEN_MINUTES"
    assert any("已存在，已更新配置" in r for r in resp.body["results"])


def test_security_hub_enabled_is_skipped(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub(enabled=True)
    _, resp = run(tmp_path, gd, sh)
    assert actions(resp)["securityhub"] == "skipped"
    assert "enable_security_hub" not in sh.calls
    assert "Security Hub: 已存在，已跳过" in resp.body["results"]


def test_both_enabled_with_partial_standards(tmp_path) -> None:
    gd, sh = StubGuardDuty(detector="det-1"), StubSecurityHub(enabled=True, standards={FSBP})
    _, resp = run(tmp_path, gd, sh)
    assert actions(resp) == {"guardduty": "updated", "securityhub": "skipped", "standards": "updated"}
    assert sh.enabled_batches == [[CIS]]


def test_all_standards_present_skips_batch(tmp_path) -> None:
    gd, sh = StubGuardDuty(detector="det-1"), StubSecurityHub(enabled=True, standards={FSBP, CIS})
    _, resp = run(tmp_path, gd, sh)
    assert actions(resp)["standards"] == "skipped" and "batch_enable_standards" not in sh.calls


def test_no_standards_requested(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub()
    _, resp = run(tmp_path, gd, sh, params={"guardduty_frequency": "360", "fsbp": "false", "cis": "false",
                                            "pci": "false"})
    assert "standards" not in actions(resp) and gd.frequency == "SIX_HOURS"


def test_already_subscribed_on_enable_is_skipped(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub(enable_error="ResourceConflictException")
    _, resp = run(tmp_path, gd, sh)
    assert resp.status == 200 and actions(resp)["securityhub"] == "skipped"


def test_guardduty_failure(tmp_path) -> None:
    gd, sh = StubGuardDuty(fail="list_detectors"), StubSecurityHub()
    rt, resp = run(tmp_path, gd, sh)
    assert resp.status == 502 and resp.body["details"]["component"] == "guardduty"
    assert resp.body["details"]["awsErrorCode"] == "AccessDeniedException"
    assert rt.repo.list_phase_statuses(DEP)["p2"] == "failed"
    assert sh.calls == []


def test_security_hub_unexpected_describe_error_fails(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub(describe_error="AccessDeniedException")
    rt, resp = run(tmp_path, gd, sh)
    assert resp.body["details"]["component"] == "securityhub" and "enable_security_hub" not in sh.calls
    assert rt.repo.list_phase_statuses(DEP)["p2"] == "failed"


def test_standards_failure_fails_phase(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub(fail="get_enabled_standards")
    rt, resp = run(tmp_path, gd, sh)
    assert resp.body["details"]["component"] == "standards"
    assert rt.repo.list_phase_statuses(DEP)["p2"] == "failed"


def test_region_and_partition_from_deployment(tmp_path) -> None:
    gd, sh = StubGuardDuty(), StubSecurityHub()
    _, resp = run(tmp_path, gd, sh, params={"fsbp": "true"}, dep="deploy-123456789012-us-gov-west-1")
    assert sh.enabled_batches == [[
        "arn:aws-us-gov:securityhub:us-gov-west-1::standards/aws-foundational-security-best-practices/v/1.0.0"]]


def test_results_do_not_include_exception_text(tmp_path) -> None:
    gd, sh = StubGuardDuty(fail="list_detectors"), StubSecurityHub()
    _, resp = run(tmp_path, gd, sh)
    assert "AccessDeniedException" not in resp.body["message"]
