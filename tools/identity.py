"""Caller identity for tool calls (fail closed).

The Gateway does not hand the Lambda a verified identity. In Phase 2 the Target will
allowlist the ``Authorization`` header and a Cognito JWT verifier (signature, issuer,
audience/client, expiry) will implement ``IdentityResolver``. Until then the default
resolver refuses every call, READ tools included.

``StaticIdentityResolver`` is for tests: it is only selected when
``MDR_TOOL_TEST_IDENTITY`` is set *and* the process is not a Lambda.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import jwt

from mdr_core.errors import UnauthenticatedError

logger = logging.getLogger(__name__)

ROLES = ("MdrViewer", "MdrOperator", "MdrAdmin")


@dataclass(frozen=True)
class Identity:
    actor_id: str
    role: str


class IdentityResolver(Protocol):
    def resolve(self, headers: dict) -> Identity:
        """Return the verified caller or raise ``UnauthenticatedError``."""


class UnverifiedIdentityResolver:
    def resolve(self, headers: dict) -> Identity:
        raise UnauthenticatedError("调用者身份验证尚未启用，工具暂不可用。")


class StaticIdentityResolver:
    def __init__(self, spec: str) -> None:
        actor, _, role = spec.partition(":")
        if not actor or role not in ROLES:
            raise ValueError("MDR_TOOL_TEST_IDENTITY must be '<actorId>:<MdrViewer|MdrOperator|MdrAdmin>'")
        self.identity = Identity(actor, role)

    def resolve(self, headers: dict) -> Identity:
        return self.identity


_JWKS_TIMEOUT_SECONDS = 3
_DENIED = "身份验证失败。"


def _default_jwks_fetcher(url: str) -> dict:
    if not url.startswith("https://"):
        raise ValueError("JWKS url must be https")
    with urllib.request.urlopen(url, timeout=_JWKS_TIMEOUT_SECONDS) as resp:  # noqa: S310 (https only)
        return json.loads(resp.read().decode("utf-8"))


class CognitoJwtIdentityResolver:
    """Verifies a Cognito access token (RS256) and maps it to an ``Identity``."""

    def __init__(
        self,
        region: str,
        user_pool_id: str,
        client_ids,
        *,
        jwks_fetcher: Callable[[str], dict] | None = None,
        leeway: int = 0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.issuer = f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}"
        self.client_ids = frozenset(client_ids)
        self._fetch = jwks_fetcher or _default_jwks_fetcher
        self._leeway = leeway
        self._clock = clock or time.time
        self._keys: dict[str, dict] = {}

    def _refresh(self) -> None:
        doc = self._fetch(f"{self.issuer}/.well-known/jwks.json")
        self._keys = {k["kid"]: k for k in doc["keys"] if isinstance(k, dict) and k.get("kid")}

    def _key_for(self, kid):
        if not isinstance(kid, str) or not kid:
            raise ValueError("kid")
        if kid not in self._keys:
            self._refresh()
        jwk = self._keys.get(kid)
        if jwk is None:
            raise ValueError("kid")
        if jwk.get("kty") != "RSA":
            raise ValueError("kty")
        return jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))

    def resolve(self, headers: dict) -> Identity:
        try:
            return self._resolve(headers)
        except UnauthenticatedError:
            raise
        except Exception:  # any failure, including JWKS fetch errors, is a denial
            logger.info("jwt verification failed")
            raise UnauthenticatedError(_DENIED) from None

    def _resolve(self, headers: dict) -> Identity:
        value = (headers or {}).get("authorization")
        if not isinstance(value, str):
            raise ValueError("no header")
        scheme, _, token = value.strip().partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token or " " in token:
            raise ValueError("bad header")
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":
            raise ValueError("alg")
        key = self._key_for(header.get("kid"))
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=self.issuer,
            leeway=self._leeway,
            options={"require": ["exp", "sub", "iss"], "verify_aud": False, "verify_exp": False, "verify_iat": False},
        )
        exp = claims["exp"]
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            raise ValueError("exp")
        if self._clock() >= exp + self._leeway:
            raise ValueError("expired")
        if claims.get("token_use") != "access":
            raise ValueError("token_use")
        if claims.get("client_id") not in self.client_ids:
            raise ValueError("client_id")
        sub = claims["sub"]
        if not isinstance(sub, str) or not sub:
            raise ValueError("sub")
        role = claims.get("mdr_role")
        if role not in ROLES:
            raise ValueError("role")
        return Identity(sub, role)


def resolver_from_settings(settings) -> IdentityResolver:
    if settings.test_identity and not settings.in_lambda:
        return StaticIdentityResolver(settings.test_identity)
    if settings.cognito_user_pool_id and settings.cognito_client_ids:
        return CognitoJwtIdentityResolver(
            settings.cognito_region or settings.cognito_user_pool_id.partition("_")[0],
            settings.cognito_user_pool_id,
            settings.cognito_client_ids,
        )
    return UnverifiedIdentityResolver()
