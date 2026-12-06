"""Stage-based filtering of the Gateway ``tools/list`` result (design §12, Property 22).

Fails closed: unknown stage, malformed name, unknown tool, or a target prefix that does
not match the catalog's target for that tool are all excluded.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from typing import Any

from tools.catalog import CATALOG, TARGETS

SEPARATOR = "___"
STAGE_ENV = "MDR_AGENT_STAGE"
DEFAULT_STAGE = "SHADOW"

STAGE_RISKS: dict[str, frozenset[str]] = {
    "SHADOW": frozenset({"READ"}),
    "APPROVED_CHANGE": frozenset({"READ", "CHANGE"}),
    "FULL_PHASE_DEPLOYMENT": frozenset({"READ", "CHANGE"}),
    "DESTRUCTIVE_OPERATIONS": frozenset({"READ", "CHANGE", "DESTRUCTIVE"}),
}


def normalize_stage(value: Any) -> str | None:
    """Canonical stage name, or None when ``value`` is not a known stage."""
    if not isinstance(value, str):
        return None
    key = value.strip().upper().replace("-", "_").replace(" ", "_")
    return key if key in STAGE_RISKS else None


def stage_from_env(environ: dict[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    return normalize_stage(env.get(STAGE_ENV, DEFAULT_STAGE)) or DEFAULT_STAGE


def tool_risk(qualified_name: Any) -> str | None:
    """Catalog risk of ``<target>___<tool>``; None if malformed, unknown or target mismatch."""
    if not isinstance(qualified_name, str) or qualified_name.count(SEPARATOR) != 1:
        return None
    target, tool = qualified_name.split(SEPARATOR)
    spec = CATALOG.get(tool)
    if spec is None or TARGETS[spec.risk] != target:
        return None
    return spec.risk


def visible_tools(stage: Any, mcp_tools: Iterable[Any]) -> list[Any]:
    """Keep the entries of an MCP ``tools/list`` result allowed at ``stage``.

    Entries may be dicts with a ``name`` or bare name strings.
    """
    stage_key = normalize_stage(stage)
    if stage_key is None:
        return []
    allowed = STAGE_RISKS[stage_key]
    out: list[Any] = []
    for tool in mcp_tools:
        name = tool.get("name") if isinstance(tool, dict) else tool
        if tool_risk(name) in allowed:
            out.append(tool)
    return out
