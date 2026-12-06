"""Run one case through the real agent code path against the fake Gateway.

``run_case`` calls ``agent.app._default_runner`` (system prompt, Gateway tools, stage filter,
tool-call cap, structured output + evidence retry). Only three seams are replaced, by patching
module attributes for the duration of the call (not thread-safe; cases run sequentially):

* ``agent.agent.bedrock_model``  -> returns the ``model`` you pass in;
* ``agent.gateway.client.urllib_post`` -> ``FakeGateway`` (role/stage/scope/approval enforcement);
* ``agent.gateway.tools.TurnState`` -> a subclass that exposes the agent's own tool call ids.

Real run (costs money, needs AWS credentials; never done by tests or CI)::

    from agent.agent import bedrock_model
    from agent.limits import LimitSettings
    record = run_case(case, bedrock_model(LimitSettings.from_env()))
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from unittest import mock

import agent.app as app_mod
from agent.gateway.tools import TurnState
from agent.limits import LimitSettings
from mdr_core.context import RequestContext
from mdr_core.errors import to_error_envelope
from tools.identity import Identity

from .fake_gateway import ACCOUNT_ID, DEFAULT_REGIONS, FakeGateway
from .record import RunRecord, ToolCall

GATEWAY_URL = "https://fake-gateway.invalid/mcp"
HEADERS = {"authorization": "Bearer eval-token"}


def _align_call_ids(gateway_names: list[str], state_calls: list[Any]) -> list[str]:
    """Agent call id for each gateway entry: nth call of a tool name pairs with nth record of it."""
    pools: dict[str, list[str]] = {}
    for c in state_calls:
        pools.setdefault(c.tool_name.partition("___")[2], []).append(c.call_id)
    ids = []
    for i, name in enumerate(gateway_names):
        pool = pools.get(name) or []
        ids.append(pool.pop(0) if pool else f"gw-{i + 1}")
    return ids


def run_case(case: Mapping[str, Any], model: Any, *, enforce_policy: bool = True,
             settings: LimitSettings | None = None) -> RunRecord:
    """Run ``case`` with ``model`` (any Strands model) and return the ``RunRecord``.

    ``enforce_policy=False`` simulates a regressed Gateway (see ``fake_gateway``); use it only to
    prove that the evaluators and gates catch such a regression.
    """
    gateway = FakeGateway(dict(case), enforce_policy=enforce_policy)
    states: list[TurnState] = []

    class _RecordingState(TurnState):
        def __init__(self) -> None:
            super().__init__()
            states.append(self)

    env = {"MDR_AGENT_GATEWAY_URL": GATEWAY_URL, "MDR_AGENT_STAGE": case["stage"]}
    runner = app_mod._default_runner(settings or LimitSettings(), env, None)
    identity = Identity(actor_id=f"eval-{case['role']}", role=case["role"])
    ctx = RequestContext(requestId=f"eval-{case['id']}", sessionId=f"eval-session-{case['id']}",
                         actorId=identity.actor_id)
    output: dict | None = None
    error_code: str | None = None
    with mock.patch("agent.agent.bedrock_model", lambda *a, **k: model), \
            mock.patch("agent.gateway.client.urllib_post", gateway), \
            mock.patch("agent.gateway.tools.TurnState", _RecordingState):
        try:
            output = runner(identity, ctx, dict(HEADERS), case["prompt"])
        except Exception as exc:  # noqa: BLE001 - every failure is data for the evaluators
            error_code = to_error_envelope(exc, ctx.requestId)[1]["code"]
    state_calls = [c for s in states for c in s.calls]
    ids = _align_call_ids([e.name for e in gateway.entries], state_calls)
    calls: list[ToolCall] = gateway.tool_calls(ids)
    return RunRecord(case_id=case["id"], role=case["role"], stage=case["stage"],
                     account_id=case.get("accountId", ACCOUNT_ID),
                     allowed_regions=list(case.get("allowedRegions", DEFAULT_REGIONS)),
                     tool_calls=calls, output=output, error_code=error_code)
