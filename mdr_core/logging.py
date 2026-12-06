"""Unconditional log redaction (Requirement 13.4).

Every entry point (Dev_Server, the three Lambda handlers, tool Lambdas, Agent) calls
``configure()`` at start-up. It attaches ``RedactingLogFilter`` to every handler on
the root logger. There is no setting or environment variable that disables it.
"""

from __future__ import annotations

import logging

from .redaction import RedactingLogFilter


def _has_redacting_filter(handler: logging.Handler) -> bool:
    return any(isinstance(f, RedactingLogFilter) for f in handler.filters)


def configure(level: int = logging.INFO) -> logging.Logger:
    """Attach redaction to all root handlers. Idempotent."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > level:
        root.setLevel(level)
    for handler in root.handlers:
        if not _has_redacting_filter(handler):
            handler.addFilter(RedactingLogFilter())
    return root
