"""Reports (task 7.6; Requirements 2.1, 6.3)."""

from __future__ import annotations

import pytest

from mdr_core.errors import ValidationError
from mdr_core.services import reports

HEALTH = {"checks": [{"name": "x", "passed": True, "detail": ""}], "totalChecks": 1, "passedChecks": 1,
          "allPassed": True}
COMPLIANCE = {"overallScore": 80, "standards": {"FSBP": 80}, "severityDistribution": {"HIGH": 1}}


def gen(t, health=HEALTH):
    return reports.generate_report(t, health=lambda: health, compliance=lambda: COMPLIANCE)


def test_acceptance() -> None:
    r = gen("acceptance")
    assert r["reportType"] == "acceptance" and r["summary"]["healthChecks"] == "1/1 通过"
    assert r["summary"]["overallScore"] == 80 and r["recommendation"].startswith("所有检查通过")
    bad = gen("acceptance", {**HEALTH, "passedChecks": 0, "allPassed": False})
    assert bad["recommendation"].startswith("部分检查未通过")


def test_sop_does_not_need_data() -> None:
    r = reports.generate_report("sop", health=lambda: 1 / 0, compliance=lambda: 1 / 0)
    assert [s["heading"] for s in r["sections"]] == ["日常运维", "告警响应", "灰度→全自动切换", "工具维护"]


def test_baseline() -> None:
    r = gen("baseline")
    assert r["baseline"]["severityDistribution"] == {"HIGH": 1} and r["generatedAt"].endswith("UTC")


def test_unknown_type() -> None:
    with pytest.raises(ValidationError):
        gen("other")
