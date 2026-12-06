"""Property 5: P2 部署幂等 (task 6.9).

Validates: Requirements 2.4, 2.10
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from mdr_core.services import deploy
from tests.unit.p2_stubs import StubGuardDuty, StubSecurityHub
from tests.unit.svc_helpers import DEP, FakeFactory, call, make_runtime

ALL = {
    "fsbp": "arn:aws:securityhub:us-east-1::standards/aws-foundational-security-best-practices/v/1.0.0",
    "cis": "arn:aws:securityhub:us-east-1::standards/cis-aws-foundations-benchmark/v/1.4.0",
    "pci": "arn:aws:securityhub:us-east-1::standards/pci-dss/v/3.2.1",
}
TF = st.sampled_from(["true", "false"])
params_st = st.fixed_dictionaries({}, optional={"guardduty_frequency": st.sampled_from(["15", "360"]),
                                                "fsbp": TF, "cis": TF, "pci": TF})


@settings(max_examples=200, deadline=None)
@given(has_detector=st.booleans(), hub_enabled=st.booleans(),
       existing=st.sets(st.sampled_from(sorted(ALL))), params=params_st)
def test_p2_idempotent(has_detector, hub_enabled, existing, params) -> None:
    gd = StubGuardDuty(detector="det-1" if has_detector else None)
    sh = StubSecurityHub(enabled=hub_enabled, standards={ALL[k] for k in existing} if hub_enabled else set())
    with tempfile.TemporaryDirectory() as d:
        rt = make_runtime(Path(d), aws=FakeFactory(guardduty=gd, securityhub=sh))
        first = call(rt, {"deploy_phase": deploy.deploy_phase}, "POST", "/deploy/p2",
                     {"deploymentId": DEP, "params": params})
        assert first.status == 200
        acts = {c["component"]: c["action"] for c in first.body["components"]}
        # First run: already-enabled services are updated/skipped without create/enable.
        if has_detector:
            assert acts["guardduty"] == "updated" and "create_detector" not in gd.calls
        if hub_enabled:
            assert acts["securityhub"] == "skipped" and "enable_security_hub" not in sh.calls

        state = (gd.state(), sh.state())
        gd.calls.clear()
        sh.calls.clear()
        second = call(rt, {"deploy_phase": deploy.deploy_phase}, "POST", "/deploy/p2",
                      {"deploymentId": DEP, "params": params})
        assert second.status == 200
        assert (gd.state(), sh.state()) == state
        assert "create_detector" not in gd.calls and "enable_security_hub" not in sh.calls
        assert "batch_enable_standards" not in sh.calls
        assert all(c["action"] in ("skipped", "updated") for c in second.body["components"])
