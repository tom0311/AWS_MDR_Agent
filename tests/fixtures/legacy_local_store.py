"""FROZEN COPY of the legacy root ``local_store.py`` (commit 926dcf4), used as a
compatibility reference by tests. Only change: ``MDR_STATE_FILE`` support.

Original docstring follows.

Local JSON file-based state store for MDR deployment state.

Replaces DynamoDB for local dev mode. Data persists across restarts.
File: .mdr-state.json in project root.
"""

import json
import os
import threading

_STATE_FILE = os.path.join(os.path.dirname(__file__), ".mdr-state.json")
_lock = threading.Lock()


def _state_file() -> str:
    """Test fixture addition: honour MDR_STATE_FILE (the only change from the original)."""
    return os.environ.get("MDR_STATE_FILE") or _STATE_FILE


def _load() -> dict:
    """Load state from file."""
    if not os.path.exists(_state_file()):
        return {}
    try:
        with open(_state_file(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def _save(data: dict):
    """Save state to file."""
    with open(_state_file(), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str, ensure_ascii=False)


def get_item(deployment_id: str) -> dict | None:
    """Get a deployment item by ID."""
    with _lock:
        data = _load()
        return data.get(deployment_id)


def get_latest() -> dict | None:
    """Get the most recent deployment item."""
    with _lock:
        data = _load()
        if not data:
            return None
        # Return the last item (most recently added)
        items = list(data.values())
        return items[-1] if items else None


def put_item(item: dict):
    """Store a deployment item (upsert by deploymentId)."""
    deployment_id = item.get("deploymentId")
    if not deployment_id:
        return
    with _lock:
        data = _load()
        data[deployment_id] = item
        _save(data)


def update_phase(deployment_id: str, phase: str, status: str):
    """Update a specific phase status."""
    if not deployment_id:
        return
    with _lock:
        data = _load()
        item = data.get(deployment_id, {})
        phases = item.get("phases", {})
        phases[phase] = status
        item["phases"] = phases
        item["deploymentId"] = deployment_id
        data[deployment_id] = item
        _save(data)


def update_status(deployment_id: str, status: str):
    """Update the overall deployment status."""
    if not deployment_id:
        return
    with _lock:
        data = _load()
        if deployment_id in data:
            data[deployment_id]["status"] = status
            _save(data)


def clear():
    """Clear all state (used by cleanup)."""
    with _lock:
        _save({})
