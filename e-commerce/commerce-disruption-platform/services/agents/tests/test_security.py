# Author: Animesh Kumar Dubey
"""Only the Java API, with a fresh token meant for this service, gets in."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from starlette.requests import Request

from app.security import ServiceAuth


def request(authorization=None):
    headers = [(b"authorization", authorization.encode())] if authorization else []
    return Request({"type": "http", "headers": headers})


def refused(auth, authorization=None):
    with pytest.raises(HTTPException) as caught:
        auth(request(authorization))
    return caught.value.status_code, caught.value.detail["code"]


def test_the_api_gets_in(issuer):
    assert issuer.auth()(request(f"Bearer {issuer.token()}")) is None


@pytest.mark.parametrize("header", [None, "Basic abc", "Bearer ", "Bearer not-a-token"])
def test_no_or_unreadable_token(issuer, header):
    assert refused(issuer.auth(), header) == (401, "SERVICE_AUTH_FAILED")


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 5},
        {"aud": "commerce-api"},
        {"iss": "http://elsewhere/realms/commerce"},
    ],
)
def test_old_foreign_or_misdirected_tokens(issuer, claims):
    assert refused(issuer.auth(), f"Bearer {issuer.token(**claims)}")[0] == 401


def test_a_forged_signature(issuer):
    forged = issuer.token(key=rsa.generate_private_key(public_exponent=65537, key_size=2048))
    assert refused(issuer.auth(), f"Bearer {forged}")[0] == 401


def test_a_person_with_a_valid_token_is_not_a_service(issuer):
    token = issuer.token(roles=["analyst"])
    assert refused(issuer.auth(), f"Bearer {token}") == (403, "SERVICE_ROLE_MISSING")
    token = issuer.token(realm_access=None)
    assert refused(issuer.auth(), f"Bearer {token}")[0] == 403


def test_keycloak_away_is_not_the_callers_fault(issuer):
    auth = issuer.auth()

    def down():
        raise jwt.PyJWKClientConnectionError("no route")

    auth.keys.fetch_data = down
    token = f"Bearer {issuer.token()}"
    assert refused(auth, token) == (503, "TOKEN_KEYS_UNAVAILABLE")


def test_without_configuration_nobody_gets_in(monkeypatch, issuer):
    for name in ("OIDC_JWK_SET_URI", "OIDC_ISSUER_URI", "OIDC_AUDIENCE"):
        monkeypatch.delenv(name, raising=False)
    auth = ServiceAuth.from_environment()
    assert auth.audience == "agent-service"
    token = f"Bearer {issuer.token()}"
    assert refused(auth, token) == (503, "SERVICE_AUTH_NOT_CONFIGURED")
