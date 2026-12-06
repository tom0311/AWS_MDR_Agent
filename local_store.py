"""DEPRECATED compatibility wrapper around ``mdr_core.repositories.local_json``.

New code must use ``mdr_core.repositories.get_repository()`` instead. This module
keeps the original function signatures for callers that have not migrated
(``cleanup.py``); it will be removed once nothing imports it.

File: ``MDR_STATE_FILE`` if set, otherwise ``.mdr-state.json`` in the project root.
The on-disk format is unchanged.
"""

import os

from mdr_core.repositories.local_json import LocalJsonRepository

_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".mdr-state.json")


def _repo() -> LocalJsonRepository:
    return LocalJsonRepository(os.environ.get("MDR_STATE_FILE") or _STATE_FILE)


def get_item(deployment_id: str) -> dict | None:
    """Get a deployment item by ID."""
    return _repo().get_deployment(deployment_id)


def get_latest() -> dict | None:
    """Get the most recent deployment item."""
    return _repo().get_latest_deployment()


def put_item(item: dict):
    """Store a deployment item (upsert by deploymentId)."""
    _repo().put_deployment(item)


def update_phase(deployment_id: str, phase: str, status: str):
    """Update a specific phase status."""
    _repo().update_phase(deployment_id, phase, status)


def update_status(deployment_id: str, status: str):
    """Update the overall deployment status."""
    _repo().update_status(deployment_id, status)


def clear():
    """Clear all deployment state (used by cleanup). Cleanup job state is kept."""
    _repo().clear_deployments()
