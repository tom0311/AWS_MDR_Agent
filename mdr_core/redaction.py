"""Credential redaction (Requirement 13).

``redact()`` removes AWS_Credential values from arbitrary nested data before it is
written to logs, traces, prompts, memory, repositories or tool results:

- values under sensitive keys (case-insensitive, ``_``/``-`` ignored) become
  ``"[REDACTED]"``;
- credential-shaped substrings inside any string (AccessKeyId, JWT, labelled
  secret/token values, bare secret keys and session tokens) become ``"[REDACTED]"``.

``redact()`` is pure and idempotent: ``redact(redact(x)) == redact(x)``.
"""

from __future__ import annotations

import logging
import re
from typing import Any

REDACTED = "[REDACTED]"

# Compared after lower-casing and removing "_" and "-".
SENSITIVE_KEYS = frozenset(
    {
        "accesskeyid",
        "secretaccesskey",
        "sessiontoken",
        "securitytoken",
        "awsaccesskeyid",
        "awssecretaccesskey",
        "awssessiontoken",
        "awssecuritytoken",
        "authorization",
        "idtoken",
        "accesstoken",
        "refreshtoken",
        "credentials",
        "jwt",
        "password",
        "secret",
    }
)

_KV_SECRET = re.compile(
    r"(?i)((?:secret|token|password)[A-Za-z_\-]*[\"']?\s*[=:]\s*[\"']?)([A-Za-z0-9/+=_\-.]{8,})"
)
_BEARER = re.compile(r"(?i)(bearer\s+)([A-Za-z0-9\-._~+/]+=*)")
SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # AccessKeyId (long-term AKIA, temporary ASIA)
    re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    # JWT: three base64url segments, header starts with {"  -> eyJ
    re.compile(r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"),
    # Bare SecretAccessKey: 40 chars of base64 alphabet with upper, lower and digit.
    re.compile(
        r"(?<![A-Za-z0-9/+=])(?=[A-Za-z0-9/+]*[a-z])(?=[A-Za-z0-9/+]*[A-Z])(?=[A-Za-z0-9/+]*\d)"
        r"[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])"
    ),
    # Bare session token or other long base64 blob.
    re.compile(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+]{100,}={0,2}(?![A-Za-z0-9/+=])"),
)


def _normalize_key(key: str) -> str:
    return key.lower().replace("_", "").replace("-", "")


def is_sensitive_key(key: Any) -> bool:
    return isinstance(key, str) and _normalize_key(key) in SENSITIVE_KEYS


def redact_text(text: str) -> str:
    """Replace credential-shaped substrings in ``text``."""
    if not text:
        return text
    out = _BEARER.sub(lambda m: m.group(1) + REDACTED, text)
    out = _KV_SECRET.sub(lambda m: m.group(1) + (m.group(2) if m.group(2) == REDACTED else REDACTED), out)
    for pattern in SENSITIVE_PATTERNS:
        out = pattern.sub(REDACTED, out)
    return out


def redact(value: Any) -> Any:
    """Return a copy of ``value`` with all AWS_Credential values removed."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: (REDACTED if is_sensitive_key(k) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact(v) for v in value)
    if isinstance(value, (bytes, bytearray)):
        return redact_text(bytes(value).decode("utf-8", errors="replace"))
    return value


def finalize_tool_result(result: Any) -> Any:
    """Single exit point for tool Lambda results (Requirement 13.4)."""
    return redact(result)


_STANDARD_RECORD_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys() | {"message", "asctime", "taskName"}
)


class RedactingLogFilter(logging.Filter):
    """Redact message, arguments, ``extra`` fields, exception and stack text."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - malformed format args; fall back to raw msg
            message = str(record.msg)
        record.msg = redact_text(message)
        record.args = None

        for key, val in list(vars(record).items()):
            if key in _STANDARD_RECORD_ATTRS:
                continue
            setattr(record, key, REDACTED if is_sensitive_key(key) else redact(val))

        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_text(record.stack_info)
        return True
