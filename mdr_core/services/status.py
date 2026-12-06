"""Deployment status, read only from the Repository (Requirement 2.1)."""

from __future__ import annotations


def _record(rt, query: dict):
    dep_id = query.get("deploymentId", "")
    return rt.repo.get_deployment(dep_id) if dep_id else rt.repo.get_latest_deployment()


def get_status(op, rt) -> dict:
    phase = op.path_params["phase"]
    item = _record(rt, op.query)
    if not item:
        return {"phase": phase, "status": "pending"}
    return {
        "deploymentId": item["deploymentId"],
        "phase": phase,
        "status": (item.get("phases") or {}).get(phase, "pending"),
        "accountId": item.get("accountId", ""),
        "region": item.get("region", ""),
    }


def get_status_all(op, rt) -> dict:
    item = _record(rt, op.query)
    if not item:
        return {"phases": {}, "connected": False}
    return {
        "deploymentId": item["deploymentId"],
        "accountId": item.get("accountId", ""),
        "region": item.get("region", ""),
        "externalId": item.get("externalId", ""),
        "connected": item.get("status") == "connected",
        "phases": item.get("phases", {}),
    }
