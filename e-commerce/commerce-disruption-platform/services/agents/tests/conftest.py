# Author: Animesh Kumar Dubey
"""Shared helpers: real signed tokens, checked against keys that are served without a network.

This file is read before coverage starts, so it imports the application only inside functions.
"""

import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "http://localhost:8081/realms/commerce"


class Issuer:
    """Signs tokens the way Keycloak does."""

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        self.jwks = {"keys": [public | {"kid": "unit", "use": "sig", "alg": "RS256"}]}

    def token(self, roles=("agent-caller",), key=None, **claims):
        body = {
            "iss": ISSUER,
            "aud": "agent-service",
            "exp": int(time.time()) + 60,
            "realm_access": {"roles": list(roles)},
        } | claims
        return jwt.encode(body, key or self.key, algorithm="RS256", headers={"kid": "unit"})

    def auth(self):
        from app.security import ServiceAuth

        auth = ServiceAuth("http://keycloak.unit/certs", ISSUER)
        auth.keys.fetch_data = lambda: self.jwks
        return auth


@pytest.fixture(scope="session")
def issuer():
    return Issuer()


@pytest.fixture
def signed_in(issuer, monkeypatch):
    """The headers of the Java API, accepted by the service."""
    import app.main as main

    monkeypatch.setitem(main.app.dependency_overrides, main.service_auth, issuer.auth())
    return {"Authorization": f"Bearer {issuer.token()}"}
