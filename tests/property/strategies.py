"""Shared Hypothesis strategies for property tests."""

from __future__ import annotations

import base64
import string

from hypothesis import strategies as st

_UPPER_DIGITS = string.ascii_uppercase + string.digits
_B64 = string.ascii_letters + string.digits + "/+"
_B64URL = string.ascii_letters + string.digits + "-_"

access_key_ids = st.builds(
    lambda prefix, body: prefix + body,
    st.sampled_from(["AKIA", "ASIA"]),
    st.text(alphabet=_UPPER_DIGITS, min_size=16, max_size=16),
)


def _secret(chars: str) -> str:
    # Guarantee upper, lower and digit so it looks like a real SecretAccessKey.
    return "A" + "a" + "1" + chars


secret_access_keys = st.text(alphabet=_B64, min_size=37, max_size=37).map(_secret)

session_tokens = st.text(alphabet=_B64, min_size=120, max_size=300).map(lambda s: "IQoJ" + s)


def _jwt(header: str, payload: str, sig: str) -> str:
    h = base64.urlsafe_b64encode(('{"alg":"RS256","k":"' + header + '"}').encode()).decode().rstrip("=")
    return f"{h}.{payload}.{sig}"


jwts = st.builds(
    _jwt,
    st.text(alphabet=string.ascii_letters, min_size=1, max_size=8),
    st.text(alphabet=_B64URL, min_size=10, max_size=60),
    st.text(alphabet=_B64URL, min_size=10, max_size=60),
)

credential_values = st.one_of(access_key_ids, secret_access_keys, session_tokens, jwts)

sensitive_keys = st.sampled_from(
    ["AccessKeyId", "SecretAccessKey", "SessionToken", "aws_access_key_id", "AWS_SECRET_ACCESS_KEY",
     "aws_session_token", "Authorization", "idToken", "accessToken", "RefreshToken", "Credentials", "jwt"]
).flatmap(lambda k: st.sampled_from([k, k.lower(), k.upper()]))

# Plain text that cannot itself look like a credential.
_LABELS = ("secret", "token", "password", "bearer")
safe_text = st.text(alphabet=string.ascii_lowercase + " .:-,中文", max_size=30).filter(
    lambda t: not any(label in t for label in _LABELS)
)
safe_keys = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=10).filter(
    lambda k: k not in {"jwt", "secret", "password", "credentials", "authorization"}
)
