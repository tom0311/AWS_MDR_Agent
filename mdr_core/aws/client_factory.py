"""AWS client creation (Requirements 2.7, 2.8, 5.8).

- No boto3 client or resource is created at import time; ``boto3`` itself is imported
  only inside ``AwsClientFactory`` methods.
- Every client created by the factory tags ``ClientError`` exceptions with a
  ``CallOrigin`` (``service:Operation`` and whether target-account credentials were
  used) so ``mdr_core.errors`` can classify them.
- ``ForbiddenClientFactory`` is injected in LOCAL_MODE: any AWS access is a bug.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..errors import CALL_ORIGIN_ATTR, CallOrigin

FALLBACK_REGION = "us-east-1"


class CredentialProvider(Protocol):
    def session_kwargs(self) -> dict[str, str]:
        """Keyword arguments for ``boto3.session.Session`` (empty = default chain)."""


class DefaultCredentialProvider:
    """Use the runtime's default credential chain (local profile or Lambda execution role)."""

    def session_kwargs(self) -> dict[str, str]:
        return {}


class AwsClientFactory:
    def __init__(self, credential_provider: CredentialProvider | None = None, default_region: str | None = None,
                 *, target_account_default: bool = False) -> None:
        self._provider = credential_provider or DefaultCredentialProvider()
        self._default_region = default_region or None
        self._target_account_default = target_account_default

    def _session(self, region: str | None):
        import boto3

        kwargs = dict(self._provider.session_kwargs())
        resolved = region or self._default_region
        if resolved:
            kwargs["region_name"] = resolved
        return boto3.session.Session(**kwargs)

    def region_name(self, region: str | None = None) -> str:
        """Resolve the effective region: explicit, factory default, session default, then us-east-1."""
        if region:
            return region
        if self._default_region:
            return self._default_region
        return self._session(None).region_name or FALLBACK_REGION

    def client(self, service: str, *, region: str | None = None, target_account: bool | None = None) -> Any:
        target = self._target_account_default if target_account is None else target_account
        client = self._session(region).client(service)
        return _tag_errors(client, service, target)

    def resource(self, service: str, *, region: str | None = None, target_account: bool | None = None) -> Any:
        target = self._target_account_default if target_account is None else target_account
        res = self._session(region).resource(service)
        _tag_errors(res.meta.client, service, target)
        return res


def _tag_errors(client: Any, service: str, target_account: bool) -> Any:
    """Wrap the client's ``_make_api_call`` so ClientErrors carry a CallOrigin.

    Generated operation methods, paginators and waiters all go through
    ``self._make_api_call``, so an instance-level override covers every call path.
    """
    from botocore.exceptions import ClientError

    original = client._make_api_call

    def _make_api_call(operation_name: str, api_params: dict) -> Any:
        try:
            return original(operation_name, api_params)
        except ClientError as exc:
            if getattr(exc, CALL_ORIGIN_ATTR, None) is None:
                setattr(exc, CALL_ORIGIN_ATTR, CallOrigin(f"{service}:{operation_name}", target_account))
            raise

    client._make_api_call = _make_api_call
    return client


class ForbiddenClientFactory:
    """Injected in LOCAL_MODE. Any attempt to create an AWS client fails loudly."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def _deny(self, what: str) -> None:
        self.calls.append(what)
        raise AssertionError(f"AWS access is forbidden in LOCAL_MODE: {what}")

    def region_name(self, region: str | None = None) -> str:
        return region or FALLBACK_REGION

    def client(self, service: str, **_: Any) -> Any:
        self._deny(f"client({service})")

    def resource(self, service: str, **_: Any) -> Any:
        self._deny(f"resource({service})")
