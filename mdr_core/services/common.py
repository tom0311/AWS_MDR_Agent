"""Helpers shared by services."""

from __future__ import annotations

import logging
from typing import Any

from ..errors import RepositoryUnavailableError

logger = logging.getLogger("mdr_core.services")


def region_from_deployment(deployment_id: str) -> str | None:
    parts = (deployment_id or "").split("-", 2)
    return parts[2] if len(parts) == 3 and parts[0] == "deploy" else None


def target_region(rt: Any, deployment_id: str = "") -> str | None:
    """Region of the deployment the user is working on.

    Order: the given ``deploymentId``; the latest deployment record; ``None`` (the
    client factory's default region). The legacy cloud mode always used the caller's
    default AWS region, which could differ from the region chosen in the wizard.
    """
    region = region_from_deployment(deployment_id)
    if region:
        return region
    try:
        latest = rt.repo.get_latest_deployment()
    except RepositoryUnavailableError:
        # Region lookup only. The Compliance Lambda has no table permissions in Phase 0
        # (conflict C10); it then uses its own region, which in the single-account MVP is
        # the deployment region. State reads elsewhere still fail closed.
        logger.warning("target_region: repository unavailable, using default region")
        return None
    return region_from_deployment((latest or {}).get("deploymentId", "")) if latest else None


def op_deployment_id(op: Any) -> str:
    """``deploymentId`` from the request body or query, '' if absent."""
    for source in (getattr(op, "body", None), getattr(op, "query", None)):
        if isinstance(source, dict) and isinstance(source.get("deploymentId"), str):
            return source["deploymentId"]
    return ""


def safe_detail(prefix: str, exc: BaseException) -> str:
    """User-facing failure text with a stable code instead of the exception message."""
    code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code") or type(exc).__name__
    return f"{prefix}（{code}）"


def error_code(exc: BaseException) -> str:
    return str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))
