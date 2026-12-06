"""Strands Agent construction (task 17.1, design §12).

The model is Claude Sonnet via a Bedrock cross-region inference profile; model id and
``max_tokens`` come from ``LimitSettings`` (D2). Tests pass a stub model and never call
Bedrock. Tools are supplied by the caller (Gateway MCP tools, task 17.2).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from strands import Agent

from .limits import LimitSettings

PROMPTS = Path(__file__).resolve().parent / "prompts"


def system_prompt() -> str:
    return (PROMPTS / "system.md").read_text(encoding="utf-8")


def bedrock_model(settings: LimitSettings, *, region: str | None = None,
                  guardrail: tuple[str, str] | None = None) -> Any:
    """Bedrock model with the configured id and token cap (imported lazily: needs boto3 creds).

    ``guardrail`` = (id, version). The input check covers only the latest user message, so tool
    results (resource IDs, ARNs) are not screened as user input; every model output is checked
    and replaced by the guardrail message when blocked.
    """
    from strands.models.bedrock import BedrockModel

    extra: dict[str, Any] = {}
    if guardrail:
        extra = {"guardrail_id": guardrail[0], "guardrail_version": guardrail[1],
                 "guardrail_latest_message": True, "guardrail_redact_output": True,
                 "guardrail_trace": "enabled"}
    return BedrockModel(model_id=settings.model_id, max_tokens=settings.max_tokens, region_name=region, **extra)


def build_agent(model: Any, tools: Sequence[Any] = (), *, hooks: Sequence[Any] = (),
                trace_attributes: dict[str, Any] | None = None, messages: list[dict] | None = None) -> Agent:
    """One Agent per invocation: tools and trace attributes are bound to the verified caller."""
    return Agent(
        model=model,
        messages=list(messages or []),  # short-term history of this actor/session only
        tools=list(tools),
        system_prompt=system_prompt(),
        hooks=list(hooks),
        trace_attributes=trace_attributes or {},
        callback_handler=None,  # no stdout streaming inside the Runtime
    )
