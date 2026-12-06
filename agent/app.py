"""AgentCore Runtime entry point (task 17.1, design §12).

``BedrockAgentCoreApp`` serves ``GET /ping`` and ``POST /invocations`` on port 8080 inside the
Runtime microVM. The Runtime's Cognito JWT authorizer rejects unauthenticated calls before
they reach this code; the handler still verifies the access token itself
(``CognitoJwtIdentityResolver``) because ``actorId`` must come from a verified ``sub``:
Memory isolation and the daily usage counter are keyed by it (spike S5).

Order per invocation (all checks fail closed):
1. session id present; 2. verified identity; 3. payload shape; 4. daily usage counter;
5. run the Agent. Errors return the standard error envelope (``to_error_envelope``) and its HTTP status.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timezone
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from starlette.responses import JSONResponse

from mdr_core import logging as mdr_logging
from mdr_core.context import RequestContext
from mdr_core.errors import ConfigError, UnauthenticatedError, ValidationError, to_error_envelope
from tools.audit import write as audit_write
from tools.identity import CognitoJwtIdentityResolver, Identity, IdentityResolver, UnverifiedIdentityResolver

from .gateway.tool_catalog import stage_from_env
from .limits import DailyUsage, LimitExceeded, LimitSettings
from .telemetry.tracing import record, span_attributes, tracer

logger = logging.getLogger("mdr.agent")

MAX_PROMPT_CHARS = 4000

# Returns the validated structured output (``PLAN_SCHEMA``; ``summary`` is the user-facing text).
AgentRunner = Callable[[Identity, RequestContext, Mapping[str, str], str], dict]


@dataclass
class Deps:
    identity: IdentityResolver
    usage: Any  # object with consume(actor_id); DailyUsage in production
    run_agent: AgentRunner


class _UsageNotConfigured:
    def consume(self, actor_id: str) -> None:
        raise LimitExceeded("usage_unavailable")


def _identity_from_env(env: Mapping[str, str]) -> IdentityResolver:
    pool = (env.get("COGNITO_USER_POOL_ID") or "").strip()
    clients = [c.strip() for c in (env.get("COGNITO_CLIENT_IDS") or "").split(",") if c.strip()]
    if not pool or not clients:
        return UnverifiedIdentityResolver()  # fail closed until configured
    region = (env.get("COGNITO_REGION") or "").strip() or pool.partition("_")[0]
    return CognitoJwtIdentityResolver(region, pool, clients)


def _memory_store(env: Mapping[str, str]) -> Any | None:
    memory_id = (env.get("MDR_AGENT_MEMORY_ID") or "").strip()
    if not memory_id:
        return None  # stateless: no history
    import boto3

    from .memory.session import AgentCoreMemoryStore

    return AgentCoreMemoryStore(boto3.client("bedrock-agentcore"), memory_id)


def _release_stage(env: Mapping[str, str]) -> Any:
    """Stage = lower of the SSM release state (validated) and the deployed Gateway stage."""
    from .release import ReleaseStage

    deployed = stage_from_env(dict(env))
    param = (env.get("MDR_AGENT_RELEASE_PARAM") or "").strip()
    if not param:
        return ReleaseStage(None, deployed)
    import boto3

    client = boto3.client("ssm")
    return ReleaseStage(lambda: client.get_parameter(Name=param)["Parameter"]["Value"], deployed)


def _default_runner(settings: LimitSettings, env: Mapping[str, str], store: Any | None = None) -> AgentRunner:
    gateway_url = (env.get("MDR_AGENT_GATEWAY_URL") or "").strip()
    release = _release_stage(env)
    guardrail_id = (env.get("MDR_AGENT_GUARDRAIL_ID") or "").strip()
    guardrail_version = (env.get("MDR_AGENT_GUARDRAIL_VERSION") or "").strip()
    guardrail = (guardrail_id, guardrail_version) if guardrail_id and guardrail_version else None

    def run(identity: Identity, ctx: RequestContext, headers: Mapping[str, str], prompt: str) -> dict:
        from .agent import bedrock_model, build_agent
        from .gateway.client import GatewayClient, urllib_post
        from .gateway.tools import ToolCallLimit, TurnState, gateway_tools
        from .memory.history import to_messages, turn_events
        from .memory.session import SessionMemory
        from .plan.output import run_validated

        if not gateway_url:
            raise ConfigError("未配置 MDR_AGENT_GATEWAY_URL。")
        # Memory is keyed by the verified actor and this session only (spike S5).
        memory = SessionMemory(store, identity.actor_id, ctx.sessionId) if store is not None else None
        history = to_messages(memory.events()) if memory is not None else []
        state = TurnState()
        # The tool Lambdas bind approvals to this session: always send the Runtime session id,
        # never a client-supplied X-Mdr-Session-Id.
        outbound = {**{k: v for k, v in headers.items() if k.lower() != "x-mdr-session-id"},
                    "X-Mdr-Session-Id": ctx.sessionId}
        tools = gateway_tools(GatewayClient(gateway_url, urllib_post), outbound, release.current(), state, ctx)
        agent = build_agent(bedrock_model(settings, guardrail=guardrail), tools=tools, messages=history,
                            hooks=[ToolCallLimit(settings.max_tool_calls, state)],
                            trace_attributes=span_attributes(ctx))
        def ask(text: str) -> Any:
            result = agent(text)
            if state.limit_hit:
                raise LimitExceeded("tool_calls")
            return result

        # Structured output + evidence check (Req 10.3/10.9): retries once, then PlanRejected.
        output = run_validated(ask, prompt, lambda: list(state.calls))
        if memory is not None:
            try:
                for event in turn_events(prompt, output["summary"]):
                    memory.add(event)  # redacted before write
            except Exception:  # noqa: BLE001 - history loss must not fail an answered turn
                logger.warning("memory write failed", extra={"requestId": ctx.requestId})
        return output

    return run


def deps_from_env(env: Mapping[str, str] | None = None) -> Deps:
    env = os.environ if env is None else env
    settings = LimitSettings.from_env(env)
    usage: Any = _UsageNotConfigured()
    if (env.get("MDR_AGENT_USAGE_TABLE") or "").strip():
        import boto3

        usage = DailyUsage(lambda: boto3.resource("dynamodb"), settings.usage_table,
                           limit=settings.daily_invocations)
    return Deps(identity=_identity_from_env(env), usage=usage, run_agent=_default_runner(settings, env, _memory_store(env)))


def handle_invocation(payload: Any, headers: Mapping[str, str] | None, session_id: str | None,
                      deps: Deps) -> tuple[int, dict]:
    """Pure handler: returns (HTTP status, body). Never raises. One ``mdr.invocation`` span per call."""
    ctx = RequestContext(requestId=str(uuid.uuid4()), sessionId=(session_id or "").strip())
    with tracer().start_as_current_span("mdr.invocation") as span:
        try:
            if not ctx.sessionId:
                raise ValidationError("缺少会话 ID。", details={"field": "sessionId"})
            lower = {str(k).lower(): v for k, v in (headers or {}).items()}
            identity = deps.identity.resolve(lower)
            if not isinstance(identity, Identity) or not identity.actor_id:
                raise UnauthenticatedError()
            ctx = ctx.with_(actorId=identity.actor_id)
            prompt = payload.get("prompt") if isinstance(payload, dict) else None
            if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
                raise ValidationError(f"prompt 必须是 1 到 {MAX_PROMPT_CHARS} 个字符的文本。",
                                      details={"field": "prompt"})
            deps.usage.consume(identity.actor_id)
            output = deps.run_agent(identity, ctx, lower, prompt.strip())
            record(span, span_attributes(ctx, {"mdr.outcome": "success"}))
            return 200, {"requestId": ctx.requestId, "sessionId": ctx.sessionId,
                         "message": output["summary"], "result": output}
        except Exception as exc:  # noqa: BLE001 - every failure becomes an error envelope
            status, body = to_error_envelope(exc, ctx.requestId)
            limit = body.get("details", {}).get("limit", "")
            record(span, span_attributes(ctx, {"mdr.outcome": "denied" if status < 500 else "error",
                                               "mdr.errorCode": body["code"], "mdr.limit": limit}))
            if body["code"] == "LIMIT_EXCEEDED":
                audit_write({"timestamp": datetime.now(timezone.utc).isoformat(), "event": "agent_invocation",
                             "requestId": ctx.requestId, "sessionId": ctx.sessionId, "actorId": ctx.actorId,
                             "outcome": "denied", "errorCode": body["code"], "limit": limit})
            logger.info("invocation rejected", extra={"requestId": ctx.requestId, "status": status})
            return status, body


mdr_logging.configure()  # redacting filter on every root handler (Req 13.4)
app = BedrockAgentCoreApp()
_deps: Deps | None = None


def _get_deps() -> Deps:
    global _deps
    if _deps is None:
        _deps = deps_from_env()
    return _deps


@app.entrypoint
def invoke(payload, context):
    status, body = handle_invocation(payload, getattr(context, "request_headers", None),
                                     getattr(context, "session_id", None), _get_deps())
    return JSONResponse(body, status_code=status)


if __name__ == "__main__":
    app.run()  # port 8080 inside the Runtime microVM; the Runtime JWT authorizer fronts it
