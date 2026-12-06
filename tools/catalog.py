"""Tool catalog (Requirements 8.1, 8.2, 8.4, 8.10).

Every tool is one ``ToolSpec`` with exactly one risk level. The risk level decides the
Gateway Target (``mdr-read-tools`` / ``mdr-change-tools`` / ``mdr-destructive-tools``)
and therefore which Cedar policy and which Lambda/IAM role apply. Schemas live in
``tools/schemas/<name>.json`` and use only the JSON Schema subset supported by
``mdr_core.contract.validation``.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from mdr_core.contract.validation import check_schema

Risk = Literal["READ", "CHANGE", "DESTRUCTIVE"]
SCHEMA_DIR = Path(__file__).with_name("schemas")

TARGETS: dict[str, str] = {"READ": "mdr-read-tools", "CHANGE": "mdr-change-tools",
                           "DESTRUCTIVE": "mdr-destructive-tools"}
APPROVAL_STAGES: dict[str, tuple[str, ...]] = {"READ": (), "CHANGE": ("PRIMARY",),
                                               "DESTRUCTIVE": ("PRIMARY", "CONFIRM")}
HANDLER_MODULES = {"READ": "tools.handlers.read", "CHANGE": "tools.handlers.change",
                   "DESTRUCTIVE": "tools.handlers.destructive"}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    risk: Risk
    description: str
    input_schema: dict
    output_schema: dict

    @property
    def target(self) -> str:
        return TARGETS[self.risk]

    @property
    def requires_approval_stages(self) -> tuple[str, ...]:
        return APPROVAL_STAGES[self.risk]

    @property
    def handler(self) -> Callable[..., Any]:
        """Resolved on first use so loading the catalog imports no service code."""
        return getattr(importlib.import_module(HANDLER_MODULES[self.risk]), self.name)


def _load() -> dict[str, ToolSpec]:
    specs: dict[str, ToolSpec] = {}
    for path in sorted(SCHEMA_DIR.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["name"] != path.stem:
            raise ValueError(f"{path.name}: name mismatch")
        if doc["risk"] not in TARGETS:
            raise ValueError(f"{path.name}: unknown risk {doc['risk']!r}")
        check_schema(doc["input"], f"{doc['name']}.input")
        check_schema(doc["output"], f"{doc['name']}.output")
        specs[doc["name"]] = ToolSpec(doc["name"], doc["risk"], doc["description"], doc["input"], doc["output"])
    return specs


CATALOG: dict[str, ToolSpec] = _load()


def tools_for_target(target: str) -> list[ToolSpec]:
    return [s for s in CATALOG.values() if s.target == target]


def mcp_tool_definitions(target: str) -> list[dict]:
    """Tool definitions for the Gateway Lambda Target (name, description, inputSchema)."""
    return [{"name": s.name, "description": s.description, "inputSchema": s.input_schema}
            for s in tools_for_target(target)]
