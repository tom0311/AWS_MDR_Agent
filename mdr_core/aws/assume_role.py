"""AssumeRole credential provider (Requirements 5.8, 8.7, 13.1).

Not used in the single-account MVP (decision D3): ``CREDENTIAL_MODE=default`` keeps the
tool Lambda's own execution role. With ``CREDENTIAL_MODE=assume_role`` the provider:

- reads the role and External ID from the deployment record (never from the caller);
- calls ``sts:AssumeRole`` on ``arn:<partition>:iam::<account>:role/MDR-CrossAccount-Role``
  with ``DurationSeconds=900``;
- keeps the temporary credentials only in this object, which lives for one tool call;
- marks every client it creates ``target_account=True``, so permission errors map to
  TARGET_ACCOUNT_ACCESS_FAILED. Any AssumeRole failure maps to the same code.
"""

from __future__ import annotations

from typing import Any

from ..errors import NotFoundError
from .client_factory import AwsClientFactory

ROLE_NAME = "MDR-CrossAccount-Role"
SESSION_NAME = "MDR-Tool"
DURATION_SECONDS = 900


def role_arn_for(deployment_id: str) -> str:
    _, account, region = deployment_id.split("-", 2)
    partition = "aws-us-gov" if region.startswith("us-gov-") else "aws"
    return f"arn:{partition}:iam::{account}:role/{ROLE_NAME}"


class AssumeRoleCredentialProvider:
    def __init__(self, deployment_id: str, repo: Any, platform: AwsClientFactory | None = None) -> None:
        self.deployment_id = deployment_id
        self._repo = repo
        self._platform = platform or AwsClientFactory()
        self._kwargs: dict[str, str] | None = None

    def session_kwargs(self) -> dict[str, str]:
        if self._kwargs is None:
            record = self._repo.get_deployment(self.deployment_id)
            external_id = (record or {}).get("externalId")
            if not external_id:
                raise NotFoundError("部署记录缺少 External ID，请先完成账户授权。")
            sts = self._platform.client("sts", target_account=False)
            creds = sts.assume_role(RoleArn=role_arn_for(self.deployment_id), RoleSessionName=SESSION_NAME,
                                    ExternalId=external_id, DurationSeconds=DURATION_SECONDS)["Credentials"]
            self._kwargs = {"aws_access_key_id": creds["AccessKeyId"],
                            "aws_secret_access_key": creds["SecretAccessKey"],
                            "aws_session_token": creds["SessionToken"]}
        return self._kwargs

    def __repr__(self) -> str:  # never print credentials
        return f"AssumeRoleCredentialProvider(deployment_id={self.deployment_id!r})"


def target_account_factory(mode: str, deployment_id: str, repo: Any, default: Any) -> Any:
    """Client factory for one tool call according to ``CREDENTIAL_MODE``."""
    if mode != "assume_role":
        return default
    region = deployment_id.split("-", 2)[2]
    return AwsClientFactory(AssumeRoleCredentialProvider(deployment_id, repo), default_region=region,
                            target_account_default=True)
