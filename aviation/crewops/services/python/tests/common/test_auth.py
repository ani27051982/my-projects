# Author: Animesh Kumar Dubey
"""The token check of the shared app: who gets in, with which role, and what stays open."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from crewops.common import auth, web
from crewops.common.bus import MemoryBus
from crewops.common.telemetry import Metrics
from crewops.ingest.service import create_app as ingest_app

sys.path.insert(0, str(Path(__file__).parents[1] / "notam"))
from notam_fakes import ILS_EST, FakeDatabase  # noqa: E402

ISSUER = "http://localhost:8180/realms/crewops"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(*roles, key=KEY, kid="k1", name="ops-anna", algorithm="RS256", **claims):
    body = {
        "iss": ISSUER,
        "sub": "id-1",
        "exp": time.time() + 300,
        "realm_access": {"roles": list(roles)},
        "preferred_username": name,
        **claims,
    }
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key, algorithm=algorithm, headers={"kid": kid})


class Issuer:
    """Keycloak's two addresses: discovery and keys."""

    def __init__(self):
        self.keys, self.down, self.calls = {"k1": KEY}, False, []

    def __call__(self, request):
        self.calls.append(request.url.path)
        if self.down:
            return httpx.Response(503)
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"jwks_uri": f"{ISSUER}/certs"})
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk
        keys = [json.loads(jwk(k.public_key())) | {"kid": kid, "alg": "RS256"} for kid, k in self.keys.items()]
        return httpx.Response(200, json={"keys": keys})


@pytest.fixture
def issuer():
    return Issuer()


@pytest.fixture
def now():
    return {"t": 0.0}


@pytest.fixture
def guarded(monkeypatch, issuer, now):
    """Makes every app built in the test check tokens against the fake issuer."""
    verifier = auth.TokenVerifier(ISSUER, transport=httpx.MockTransport(issuer), clock=lambda: now["t"])
    monkeypatch.setattr(web, "verifier_from_env", lambda: verifier)
    return verifier


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


def test_no_token_is_401_and_probes_and_metrics_stay_open(guarded):
    c = TestClient(ingest_app())
    for method, path in (("GET", "/replay/status"), ("POST", "/replay"), ("POST", "/sources/poll")):
        r = c.request(method, path)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert c.get("/replay/status", headers={"Authorization": "Basic YTpi"}).status_code == 401
    for path in ("/health/live", "/health/ready", "/health/breakers", "/metrics"):
        assert c.get(path).status_code == 200


@pytest.mark.parametrize(
    "bad",
    [
        {"key": OTHER_KEY},
        {"iss": "http://elsewhere/realms/crewops"},
        {"iss": None},
        {"exp": time.time() - 120},
        {"exp": None},
        {"kid": "k9"},
        {"sub": None, "name": None},
        {"algorithm": "HS256", "key": "x" * 40},
    ],
)
def test_a_wrong_token_is_401(guarded, bad):
    r = TestClient(ingest_app()).get("/replay/status", headers=bearer(token("controller", **bad)))
    assert r.status_code == 401 and "invalid_token" in r.headers["www-authenticate"]
    assert TestClient(ingest_app()).get("/replay/status", headers=bearer("not.a.token")).status_code == 401


@pytest.mark.parametrize(
    "role,read,act",
    [
        ("controller", 200, 200),
        ("scheduler", 200, 200),
        ("dispatcher", 200, 200),
        ("viewer", 200, 403),
        ("rules-owner", 200, 403),
        ("ml-owner", 200, 403),
        ("crew", 403, 403),
    ],
)
def test_what_each_role_may_do(guarded, role, read, act):
    c, headers = TestClient(ingest_app()), bearer(token(role))
    assert c.get("/replay/status", headers=headers).status_code == read
    assert c.post("/replay/stop", headers=headers).status_code == act


def test_a_token_without_realm_roles_may_do_nothing(guarded):
    c = TestClient(ingest_app())
    for access in (None, "controller", {"roles": "controller"}):
        assert c.get("/replay/status", headers=bearer(token(realm_access=access))).status_code == 403


def test_the_reviewer_is_the_signed_in_person(guarded):
    from crewops.notam.app import create_app
    from crewops.notam.llm import StandInLlm
    from crewops.notam.service import NotamService
    from crewops.notam.store import NotamRepository, ReviewQueue

    db, bus = FakeDatabase(), MemoryBus()
    c = TestClient(create_app(NotamService(StandInLlm(), NotamRepository(db), ReviewQueue(db), bus=bus)))
    ops = bearer(token("scheduler"))
    c.post("/notams/parse", json={"notam_id": "B2001/26", "station": "SFO", "text": ILS_EST}, headers=ops)
    body = {"notam_id": "B2001/26", "reviewer": "somebody-else"}
    assert c.post("/notams/review/confirm", json=body).status_code == 401
    assert c.post("/notams/review/confirm", json=body, headers=bearer(token("viewer"))).status_code == 403
    assert c.post("/notams/review/confirm", json=body, headers=ops).status_code == 200
    assert bus.messages["notam.parsed.v1"][0]["confirmed_by"] == "ops-anna"
    assert c.get("/notams/B2001/26", headers=ops).json()["confirmed_by"] == "ops-anna"


def test_keys_are_kept_renewed_and_not_asked_for_at_every_bad_token(guarded, issuer, now):
    guarded.verify(token("viewer"))
    guarded.verify(token("viewer"))
    assert len(issuer.calls) == 2, "discovery and keys, once"
    issuer.keys = {"k2": OTHER_KEY}  # the issuer changed its key
    with pytest.raises(jwt.InvalidTokenError):
        guarded.verify(token("viewer", key=OTHER_KEY, kid="k2"))
    assert len(issuer.calls) == 2, "asked a moment ago"
    now["t"] = 11
    assert guarded.verify(token("viewer", key=OTHER_KEY, kid="k2")).roles == {"viewer"}
    issuer.down, now["t"] = True, 400
    assert guarded.verify(token("viewer", key=OTHER_KEY, kid="k2")).name == "ops-anna", "the known keys still serve"


def test_without_keys_the_answer_is_503(guarded, issuer):
    issuer.down = True
    r = TestClient(ingest_app()).get("/replay/status", headers=bearer(token("viewer")))
    assert r.status_code == 503 and r.headers["retry-after"] == "10"


def test_the_check_is_on_unless_it_is_switched_off():
    on = auth.verifier_from_env({"OIDC_ISSUER_URI": "http://kc/realms/x", "OIDC_JWK_SET_URI": "http://kc/certs"})
    assert (on.issuer, on.jwks_uri) == ("http://kc/realms/x", "http://kc/certs")
    assert auth.verifier_from_env({}).issuer == ISSUER
    assert auth.verifier_from_env({"AUTH_ENABLED": "0"}) is not None, "only the word false turns it off"
    assert auth.verifier_from_env({"AUTH_ENABLED": "false"}) is None


def test_the_given_key_address_needs_no_discovery(issuer):
    verifier = auth.TokenVerifier(ISSUER, f"{ISSUER}/certs", transport=httpx.MockTransport(issuer))
    assert verifier.verify(token("viewer")).name == "ops-anna" and issuer.calls == ["/realms/crewops/certs"]


def test_the_shared_app_uses_the_switch(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    app = web.base_app("svc", Metrics("svc"))
    app.get("/x")(lambda: {})
    assert TestClient(app).get("/x").status_code == 401
    monkeypatch.setenv("AUTH_ENABLED", "false")
    app = web.base_app("svc", Metrics("svc"))
    app.get("/x")(lambda: {})
    assert TestClient(app).get("/x").status_code == 200
