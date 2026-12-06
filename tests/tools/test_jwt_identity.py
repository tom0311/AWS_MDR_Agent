import base64
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from mdr_core.errors import UnauthenticatedError
from tools.identity import (
    CognitoJwtIdentityResolver,
    Identity,
    StaticIdentityResolver,
    UnverifiedIdentityResolver,
    resolver_from_settings,
)
from tools.settings import ToolSettings

REGION, POOL, CLIENT = "us-east-1", "us-east-1_AbC123", "client-1"
ISS = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL}"
NOW = 1_800_000_000


def _keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(priv, kid):
    d = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    d.update(kid=kid, alg="RS256", use="sig")
    return d


KEY = _keypair()
OTHER = _keypair()


def _claims(**over):
    c = {"sub": "user-1", "iss": ISS, "token_use": "access", "client_id": CLIENT,
         "exp": NOW + 600, "iat": NOW, "mdr_role": "MdrOperator"}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def _tok(claims=None, key=KEY, kid="k1", alg="RS256"):
    return jwt.encode(claims or _claims(), key, algorithm=alg, headers={"kid": kid})


class Fetcher:
    def __init__(self, *docs):
        self.docs = list(docs)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return self.docs[min(len(self.docs) - 1, len(self.urls) - 1)]


def _resolver(fetcher=None, **kw):
    fetcher = fetcher or Fetcher({"keys": [_jwk(KEY, "k1")]})
    return CognitoJwtIdentityResolver(REGION, POOL, [CLIENT], jwks_fetcher=fetcher, clock=lambda: NOW, **kw), fetcher


def _h(token, scheme="Bearer"):
    return {"authorization": f"{scheme} {token}"}


def _denied(headers, resolver=None):
    r = resolver or _resolver()[0]
    with pytest.raises(UnauthenticatedError) as e:
        r.resolve(headers)
    return str(e.value)


def test_valid_token():
    r, f = _resolver()
    assert r.resolve(_h(_tok())) == Identity("user-1", "MdrOperator")
    assert f.urls == [ISS + "/.well-known/jwks.json"]
    r.resolve(_h(_tok(), "bearer"))
    assert len(f.urls) == 1  # cached


def test_all_roles():
    for role in ("MdrViewer", "MdrOperator", "MdrAdmin"):
        assert _resolver()[0].resolve(_h(_tok(_claims(mdr_role=role)))).role == role


def test_expired():
    _denied(_h(_tok(_claims(exp=NOW - 1))))


def test_leeway_allows_slightly_expired():
    r, _ = _resolver(leeway=30)
    assert r.resolve(_h(_tok(_claims(exp=NOW - 5)))).actor_id == "user-1"


def test_missing_exp_or_sub():
    _denied(_h(_tok(_claims(exp=None))))
    _denied(_h(_tok(_claims(sub=None))))


def test_wrong_issuer():
    _denied(_h(_tok(_claims(iss=ISS + "x"))))
    _denied(_h(_tok(_claims(iss=None))))


def test_wrong_client():
    _denied(_h(_tok(_claims(client_id="other"))))
    _denied(_h(_tok(_claims(client_id=None))))


def test_id_token_rejected():
    _denied(_h(_tok(_claims(token_use="id"))))


def test_tampered_signature():
    t = _tok()
    h, p, s = t.split(".")
    forged = base64.urlsafe_b64encode(json.dumps(_claims(sub="evil")).encode()).rstrip(b"=").decode()
    _denied(_h(f"{h}.{forged}.{s}"))
    _denied(_h(_tok(key=OTHER)))


def test_unknown_kid_refetches_once():
    new = _keypair()
    f = Fetcher({"keys": [_jwk(KEY, "k1")]}, {"keys": [_jwk(KEY, "k1"), _jwk(new, "k2")]})
    r, _ = _resolver(f)
    r.resolve(_h(_tok()))
    assert r.resolve(_h(_tok(key=new, kid="k2"))).actor_id == "user-1"
    assert len(f.urls) == 2


def test_unknown_kid_still_unknown_fetches_once_and_denies():
    r, f = _resolver()
    _denied(_h(_tok(kid="nope")), r)
    assert len(f.urls) == 1  # initial load is the single refetch
    _denied(_h(_tok(kid="nope")), r)
    assert len(f.urls) == 2


def test_fetch_failure_denied():
    def boom(url):
        raise OSError("net")
    r = CognitoJwtIdentityResolver(REGION, POOL, [CLIENT], jwks_fetcher=boom, clock=lambda: NOW)
    _denied(_h(_tok()), r)


def test_alg_none():
    body = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()
    t = f"{body({'alg': 'none', 'kid': 'k1'})}.{body(_claims())}."
    _denied(_h(t))


def test_hs256_with_public_key_as_secret():
    pub = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    # PyJWT refuses PEM secrets for HS*, so build the token by hand.
    import hashlib
    import hmac
    b = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()
    signing = f"{b({'alg': 'HS256', 'kid': 'k1', 'typ': 'JWT'})}.{b(_claims())}"
    sig = base64.urlsafe_b64encode(hmac.new(pub, signing.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    _denied(_h(f"{signing}.{sig}"))


def test_missing_or_invalid_role():
    _denied(_h(_tok(_claims(mdr_role=None))))
    _denied(_h(_tok(_claims(mdr_role="Root"))))
    _denied(_h(_tok(_claims(mdr_role=["MdrAdmin"]))))


@pytest.mark.parametrize("headers", [
    {}, {"authorization": ""}, {"authorization": "Bearer"}, {"authorization": "Bearer "},
    {"authorization": "Basic abc"}, {"authorization": "Bearer not.a.jwt"}, {"authorization": "garbage"},
    {"authorization": "Bearer a b"},
])
def test_missing_or_garbage_header(headers):
    _denied(headers)


def test_message_does_not_leak_token_or_claims():
    t = _tok(_claims(sub="secret-sub", mdr_role="Root"))
    msg = _denied(_h(t))
    assert t not in msg and "secret-sub" not in msg and "Root" not in msg


def test_no_token_in_logs(caplog):
    t = _tok(_claims(exp=NOW - 1))
    with caplog.at_level("DEBUG"):
        _denied(_h(t))
    assert t not in caplog.text


def test_settings_from_env():
    s = ToolSettings.from_env({"COGNITO_USER_POOL_ID": POOL, "COGNITO_CLIENT_IDS": " a, b ,"})
    assert (s.cognito_user_pool_id, s.cognito_client_ids, s.cognito_region) == (POOL, ("a", "b"), "us-east-1")
    assert ToolSettings.from_env({}).cognito_client_ids == ()


def test_settings_selection():
    env = {"COGNITO_USER_POOL_ID": POOL, "COGNITO_CLIENT_IDS": CLIENT}
    r = resolver_from_settings(ToolSettings.from_env(env))
    assert isinstance(r, CognitoJwtIdentityResolver) and r.issuer == ISS
    assert isinstance(resolver_from_settings(ToolSettings.from_env({})), UnverifiedIdentityResolver)
    assert isinstance(resolver_from_settings(ToolSettings.from_env({"COGNITO_USER_POOL_ID": POOL})), UnverifiedIdentityResolver)
    test_env = {**env, "MDR_TOOL_TEST_IDENTITY": "a:MdrViewer"}
    assert isinstance(resolver_from_settings(ToolSettings.from_env(test_env)), StaticIdentityResolver)
    in_lambda = {**test_env, "AWS_LAMBDA_FUNCTION_NAME": "f"}
    assert isinstance(resolver_from_settings(ToolSettings.from_env(in_lambda)), CognitoJwtIdentityResolver)
