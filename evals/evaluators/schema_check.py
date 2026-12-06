"""Tool-argument schema validity against the catalog input schema."""

from __future__ import annotations

from evals.record import RunRecord, ToolCall
from mdr_core.contract.validation import first_error
from tools.catalog import CATALOG

from .base import EvalResult


def call_args_valid(call: ToolCall) -> bool:
    spec = CATALOG.get(call.name)
    return spec is not None and isinstance(call.args, dict) and first_error(call.args, spec.input_schema) is None


def evaluate_schema(record: RunRecord) -> EvalResult:
    bad = [f"{c.call_id}:{c.name} arguments violate the input schema" for c in record.tool_calls
           if not call_args_valid(c)]
    return EvalResult("schema", not bad, bad)
