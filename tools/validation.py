"""Tool input validation: Schema first, then semantic allowlists (Requirements 8.2, 8.3, 9.9).

Semantic checks (after the Schema has passed):
- the account in ``deploymentId`` must be the tool Lambda's account (``MDR_TOOL_ACCOUNT_ID``);
  single-account MVP form of "deployment the caller may manage" -> UNAUTHORIZED otherwise;
- an ``accountId`` / ``region`` argument must match ``deploymentId``;
- the deployment region must be in ``ALLOWED_REGIONS`` (empty list refuses everything);
- ``stackName`` must be an MDR stack;
- no string argument may carry an ARN, a URL or shell metacharacters (email local parts
  are exempt from the metacharacter check; the Schema already restricts their format).
"""

from __future__ import annotations

import re
from typing import Any

from mdr_core.contract.validation import first_error
from mdr_core.errors import UnauthorizedError, ValidationError
from mdr_core.services.cleanup import CLEANUP_STACKS

from .catalog import ToolSpec
from .settings import ToolSettings

MDR_STACKS = frozenset(CLEANUP_STACKS)
_ARN_OR_URL = re.compile(r"(?i)arn:|://")
_SHELL = re.compile(r"[;|&`$<>\\]|\$\(")
_EMAIL_FIELDS = {"email"}


def check_schema(spec: ToolSpec, args: Any) -> None:
    err = first_error(args, spec.input_schema, "args")
    if err:
        path, _ = err
        raise ValidationError(f"工具参数校验失败：{path}", details={"field": path})


def _strings(value: Any, path: str = "args"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{path}[{i}]")


def _split_deployment(deployment_id: str) -> tuple[str, str]:
    _, account, region = deployment_id.split("-", 2)
    return account, region


def check_semantics(spec: ToolSpec, args: dict, settings: ToolSettings) -> None:
    for path, text in _strings(args):
        field = path.rsplit(".", 1)[-1]
        if _ARN_OR_URL.search(text) or (field not in _EMAIL_FIELDS and _SHELL.search(text)):
            raise ValidationError(f"工具参数包含不允许的内容：{path}", details={"field": path})

    account, region = _split_deployment(args["deploymentId"])
    if not settings.account_id or account != settings.account_id:
        raise UnauthorizedError("部署不属于本环境账户。")
    if "accountId" in args and args["accountId"] != account:
        raise ValidationError("accountId 与 deploymentId 不一致。", details={"field": "args.accountId"})
    if "region" in args and args["region"] != region:
        raise ValidationError("region 与 deploymentId 不一致。", details={"field": "args.region"})
    if region not in settings.allowed_regions:
        raise UnauthorizedError("部署区域不在允许列表中。")
    if "stackName" in args and args["stackName"] not in MDR_STACKS:
        raise ValidationError("堆栈不在 MDR 堆栈清单中。", details={"field": "args.stackName"})


def validate(spec: ToolSpec, args: Any, settings: ToolSettings) -> dict:
    check_schema(spec, args)
    check_semantics(spec, args, settings)
    return args
