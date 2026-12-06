"""JSON Schema subset validator (Requirements 5.1, 5.6). Standard library only.

Supported keywords: ``type`` (string or list), ``required``, ``properties``,
``additionalProperties`` (boolean), ``enum``, ``pattern`` (``re.search``; patterns in
the contract are anchored), ``minLength``, ``maxLength``, ``format: email``, ``items``,
``maxItems``. Unknown keywords are rejected when the schema is checked, so a typo in
the contract cannot silently disable a rule.

``first_error(instance, schema)`` returns ``(path, reason)`` for the first failure or
``None``. Paths look like ``body``, ``body.params.email``, ``body.items[2]``.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

SUPPORTED = frozenset({"type", "required", "properties", "additionalProperties", "enum", "pattern", "minLength",
                       "maxLength", "format", "items", "maxItems", "description"})
_EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)+$")

ROOT = "body"


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "null":
        return value is None
    raise ValueError(f"unsupported type {expected!r}")


def check_schema(schema: dict, path: str = "schema") -> None:
    """Raise ValueError if ``schema`` uses unsupported keywords."""
    unknown = set(schema) - SUPPORTED
    if unknown:
        raise ValueError(f"{path}: unsupported keywords {sorted(unknown)}")
    if "format" in schema and schema["format"] != "email":
        raise ValueError(f"{path}: unsupported format {schema['format']!r}")
    for name, sub in (schema.get("properties") or {}).items():
        check_schema(sub, f"{path}.properties.{name}")
    if isinstance(schema.get("items"), dict):
        check_schema(schema["items"], f"{path}.items")
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        raise ValueError(f"{path}: additionalProperties must be boolean")


def first_error(instance: Any, schema: dict, path: str = ROOT) -> tuple[str, str] | None:
    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(instance, t) for t in types):
            return path, f"expected {'/'.join(types)}"

    if "enum" in schema and instance not in schema["enum"]:
        return path, "not an allowed value"

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            return path, "too short"
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            return path, "too long"
        if "pattern" in schema and not _compile(schema["pattern"]).search(instance):
            return path, "does not match pattern"
        if schema.get("format") == "email" and not _EMAIL.match(instance):
            return path, "not an email address"

    if isinstance(instance, dict):
        props = schema.get("properties") or {}
        for name in schema.get("required") or []:
            if name not in instance:
                return f"{path}.{name}", "required"
        if schema.get("additionalProperties") is False:
            for name in instance:
                if name not in props:
                    return f"{path}.{name}", "unexpected field"
        for name, sub in props.items():
            if name in instance:
                err = first_error(instance[name], sub, f"{path}.{name}")
                if err:
                    return err

    if isinstance(instance, list):
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            return path, "too many items"
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(instance):
                err = first_error(item, schema["items"], f"{path}[{i}]")
                if err:
                    return err
    return None


def is_valid(instance: Any, schema: dict) -> bool:
    return first_error(instance, schema) is None
