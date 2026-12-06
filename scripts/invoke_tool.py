#!/usr/bin/env python3
"""Run one MDR tool locally through ``invoke_tool`` (task 13.13).

Usage:
    .venv/bin/python scripts/invoke_tool.py <tool> '<json args>'

Environment: MDR_TOOL_ACCOUNT_ID, ALLOWED_REGIONS, MDR_TOOL_TEST_IDENTITY=<actor>:<MdrViewer|MdrOperator|MdrAdmin>,
MDR_STATE_FILE (optional local state file).

Limits:
- Only runs with LOCAL_MODE enabled (the default); LOCAL_MODE=false is refused.
- LOCAL_MODE uses a ForbiddenClientFactory, and tools call AWS services directly rather
  than the simulator, so tools that need AWS fail with an error. Tools that only read the
  local Repository (for example get_deployment_status) work.
- CHANGE and DESTRUCTIVE tools stay blocked: approvals use DenyAllApprovalVerifier.

Prints the result as JSON. Exit code 0 when ok, 1 otherwise (2 for usage errors).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: invoke_tool.py <tool> '<json args>'", file=sys.stderr)
        return 2
    from mdr_core.config import Settings, is_local_mode
    if not is_local_mode(os.environ):
        print("refused: invoke_tool.py only runs with LOCAL_MODE enabled (LOCAL_MODE=false is not allowed).",
              file=sys.stderr)
        return 1
    try:
        args = json.loads(argv[2])
    except json.JSONDecodeError as exc:
        print(f"invalid JSON args: {exc}", file=sys.stderr)
        return 2

    from mdr_core.context import RequestContext
    from mdr_core.runtime import build_runtime
    from tools.approvals import DenyAllApprovalVerifier
    from tools.identity import resolver_from_settings
    from tools.runtime import invoke_tool
    from tools.settings import ToolSettings

    settings = ToolSettings.from_env()
    rt = build_runtime(Settings.from_env())
    result = invoke_tool(argv[1], args, ctx=RequestContext(requestId=f"cli-{uuid.uuid4().hex[:12]}", sessionId="cli"),
                         rt=rt, settings=settings, identity_resolver=resolver_from_settings(settings),
                         approvals=DenyAllApprovalVerifier())
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
