"""Tool layer settings (environment of the three tool Lambdas)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from mdr_core.errors import ConfigError

CREDENTIAL_MODES = ("default", "assume_role")


@dataclass(frozen=True)
class ToolSettings:
    account_id: str = ""                    # MDR_TOOL_ACCOUNT_ID: the account deployments must belong to
    allowed_regions: tuple[str, ...] = ()   # ALLOWED_REGIONS: empty means every region is refused
    target: str = ""                        # MDR_TOOL_TARGET: Gateway Target this Lambda serves
    credential_mode: str = "default"        # CREDENTIAL_MODE (decision D3: default in the MVP)
    test_identity: str = ""                 # MDR_TOOL_TEST_IDENTITY: tests only, ignored inside Lambda
    in_lambda: bool = False
    cognito_user_pool_id: str = ""          # COGNITO_USER_POOL_ID
    cognito_client_ids: tuple[str, ...] = ()  # COGNITO_CLIENT_IDS (comma list)
    cognito_region: str = ""                # COGNITO_REGION; default: region part of the pool id
    approvals_table: str = ""               # APPROVALS_TABLE_NAME: empty keeps every CHANGE/DESTRUCTIVE call denied

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ToolSettings":
        env = os.environ if env is None else env
        mode = env.get("CREDENTIAL_MODE", "").strip() or "default"
        if mode not in CREDENTIAL_MODES:
            raise ConfigError("CREDENTIAL_MODE 必须为 default 或 assume_role。")
        regions = tuple(r.strip() for r in env.get("ALLOWED_REGIONS", "").split(",") if r.strip())
        if any(r.startswith("cn-") for r in regions):
            raise ConfigError("ALLOWED_REGIONS 不能包含中国区（决策 D6）。")
        pool_id = env.get("COGNITO_USER_POOL_ID", "").strip()
        client_ids = tuple(c.strip() for c in env.get("COGNITO_CLIENT_IDS", "").split(",") if c.strip())
        cognito_region = env.get("COGNITO_REGION", "").strip() or pool_id.partition("_")[0]
        return cls(
            account_id=env.get("MDR_TOOL_ACCOUNT_ID", "").strip(),
            allowed_regions=regions,
            target=env.get("MDR_TOOL_TARGET", "").strip(),
            credential_mode=mode,
            test_identity=env.get("MDR_TOOL_TEST_IDENTITY", "").strip(),
            in_lambda=bool(env.get("AWS_LAMBDA_FUNCTION_NAME")),
            cognito_user_pool_id=pool_id,
            cognito_client_ids=client_ids,
            cognito_region=cognito_region,
            approvals_table=env.get("APPROVALS_TABLE_NAME", "").strip(),
        )
