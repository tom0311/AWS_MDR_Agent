"""Render AgentCore Policy Cedar templates (design section 11).

Placeholders ``{{GATEWAY_ARN}}``, ``{{ACCOUNT_ID}}`` and ``{{ALLOWED_REGIONS}}`` are filled
from validated values only. Anything that does not match the strict patterns is rejected,
so no value can inject Cedar syntax.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

POLICY_DIR = Path(__file__).parent

BASE_POLICIES = ("read", "change", "destructive", "scope")
STAGE_FILES: dict[str, str | None] = {
    "SHADOW": "stage-shadow",
    "APPROVED_CHANGE": "stage-change",
    "FULL_PHASE_DEPLOYMENT": "stage-change",
    "DESTRUCTIVE_OPERATIONS": None,
}
ALL_POLICIES = BASE_POLICIES + ("stage-shadow", "stage-change")

_ACCOUNT_RE = re.compile(r"\d{12}")
_REGION_RE = re.compile(r"[a-z]{2}(-gov)?-[a-z]+-\d")
_ARN_RE = re.compile(
    r"arn:aws(-us-gov)?:bedrock-agentcore:[a-z]{2}(-gov)?-[a-z]+-\d:\d{12}:gateway/[A-Za-z0-9][A-Za-z0-9-]{0,99}"
)


def _check_account(account_id: str) -> str:
    if not isinstance(account_id, str) or not _ACCOUNT_RE.fullmatch(account_id):
        raise ValueError("account_id must be exactly 12 digits")
    return account_id


def _check_regions(regions: Iterable[str]) -> list[str]:
    if isinstance(regions, str):
        raise ValueError("allowed_regions must be a collection of region names")
    out = list(regions)
    if not out:
        raise ValueError("allowed_regions must not be empty")
    for r in out:
        if not isinstance(r, str) or not _REGION_RE.fullmatch(r) or r.startswith("cn-"):
            raise ValueError(f"invalid or unsupported region: {r!r}")
    return sorted(set(out))


def _check_arn(arn: str) -> str:
    if not isinstance(arn, str) or not _ARN_RE.fullmatch(arn):
        raise ValueError("gateway_arn is not a valid AgentCore Gateway ARN")
    return arn


def render(name: str, *, gateway_arn: str, account_id: str, allowed_regions: Iterable[str]) -> str:
    """Return the rendered Cedar text of policy file ``name`` (without extension)."""
    if name not in ALL_POLICIES:
        raise ValueError(f"unknown policy: {name!r}")
    arn = _check_arn(gateway_arn)
    account = _check_account(account_id)
    regions = _check_regions(allowed_regions)
    text = (POLICY_DIR / f"{name}.cedar").read_text(encoding="utf-8")
    regions_literal = "[" + ", ".join(f'"{r}"' for r in regions) + "]"
    return (text.replace("{{GATEWAY_ARN}}", arn)
                .replace("{{ACCOUNT_ID}}", account)
                .replace("{{ALLOWED_REGIONS}}", regions_literal))


def render_set(stage: str, *, gateway_arn: str, account_id: str, allowed_regions: Iterable[str]) -> list[str]:
    """Rendered policies in force for a release stage: the four base files plus the stage file, if any."""
    if stage not in STAGE_FILES:
        raise ValueError(f"unknown stage: {stage!r}")
    names = list(BASE_POLICIES)
    if STAGE_FILES[stage]:
        names.append(STAGE_FILES[stage])
    kw = dict(gateway_arn=gateway_arn, account_id=account_id, allowed_regions=allowed_regions)
    return [render(n, **kw) for n in names]
