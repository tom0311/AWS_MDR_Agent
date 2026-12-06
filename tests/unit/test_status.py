"""Status queries read only the Repository (task 7.3; Requirement 2.1)."""

from __future__ import annotations

from mdr_core.aws.client_factory import ForbiddenClientFactory
from mdr_core.services import status

from .svc_helpers import DEP, call, make_runtime

H = {"get_status": status.get_status, "get_status_all": status.get_status_all}


def test_empty(tmp_path) -> None:
    rt = make_runtime(tmp_path, aws=ForbiddenClientFactory())
    assert call(rt, H, "GET", "/status/all").body == {"phases": {}, "connected": False}
    assert call(rt, H, "GET", "/status/p1").body == {"phase": "p1", "status": "pending"}


def test_latest_and_by_id(tmp_path) -> None:
    rt = make_runtime(tmp_path, aws=ForbiddenClientFactory())
    rt.repo.put_deployment({"deploymentId": DEP, "accountId": "123456789012", "region": "us-east-1",
                            "externalId": "e", "status": "connected", "phases": {"p1": "done"}})
    rt.repo.update_phase("deploy-999999999999-us-west-2", "p2", "running")
    latest = call(rt, H, "GET", "/status/all").body
    assert latest["deploymentId"] == "deploy-999999999999-us-west-2" and latest["connected"] is False
    by_id = call(rt, H, "GET", "/status/all", query={"deploymentId": DEP}).body
    assert by_id == {"deploymentId": DEP, "accountId": "123456789012", "region": "us-east-1", "externalId": "e",
                     "connected": True, "phases": {"p1": "done"}}
    one = call(rt, H, "GET", "/status/p1", query={"deploymentId": DEP}).body
    assert one == {"deploymentId": DEP, "phase": "p1", "status": "done", "accountId": "123456789012",
                   "region": "us-east-1"}
    assert call(rt, H, "GET", "/status/p5", query={"deploymentId": DEP}).body["status"] == "pending"
    assert rt.aws.calls == []
