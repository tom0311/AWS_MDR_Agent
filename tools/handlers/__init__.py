"""Tool handlers: ``handler(args, rt, ctx) -> dict``.

Handlers receive arguments that already passed Schema, semantic and approval checks.
They map tool arguments onto the existing ``mdr_core`` services, so tools and the
wizard API share one implementation.
"""

from __future__ import annotations

from types import SimpleNamespace


def op(*, body: dict | None = None, query: dict | None = None, path_params: dict | None = None, ctx=None):
    """Minimal OperationRequest for calling an ``mdr_core`` service from a tool."""
    return SimpleNamespace(body=body or {}, query=query or {}, path_params=path_params or {}, ctx=ctx, headers={},
                           route=None)
