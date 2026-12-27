# Author: Animesh Kumar Dubey
"""Service tokens, circuit breakers and the switches that all replicas share."""

import time
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address

import httpx
import pytest
import redis
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient
from feast.infra.online_stores.redis import RedisOnlineStore
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from app.health import HealthMonitor
from app.main import create_app
from app.online_features import FeatureServerClient, SharedHealth
from app.policy import NeuralLinearPolicy
from app.reasons import VllmNormaliser
from app.resilience import Guard, Unavailable
from app.security import ServiceAuth
from app.shared_state import KEY, RedisSwitches, Switches, connect
from tests.test_api import CANDIDATES, CONTEXT
from tests.test_api_platform import _route, _settings


def test_callers_need_a_token_with_the_right_role(trained, admin_auth):
    _, _, out = trained
    client = TestClient(create_app(_settings(out, **admin_auth.settings)))
    body = {"request_id": "p", "context": CONTEXT, "candidates": CANDIDATES}

    def status(headers, path="/v1/route"):
        return client.post(path, json=body, headers=headers).status_code

    assert status(admin_auth.header("route-caller")) == 200
    assert status({}) == 401
    assert status({"Authorization": "Basic abc"}) == 401
    assert status({"Authorization": "Bearer abc"}) == 401
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bad in (
        admin_auth.header("route-caller", key=stranger),
        admin_auth.header("route-caller", aud="another-service"),
        admin_auth.header("route-caller", iss="http://evil"),
        admin_auth.header("route-caller", exp=int(time.time()) - 10),
    ):
        assert status(bad) == 401
    assert status(admin_auth.header("viewer")) == 403
    assert status(admin_auth.header(realm_access=None)) == 403
    switch = "/v1/admin/kill-switch?enabled=true"
    assert status(admin_auth.header("route-caller"), switch) == 403
    assert client.get("/healthz").status_code == 200, "probes carry no token"


def test_without_oidc_calls_are_open_but_admin_is_closed(trained):
    _, _, out = trained
    client = TestClient(create_app(_settings(out)))
    assert _route(client)["mode"] == "bandit"
    assert client.post("/v1/admin/kill-switch?enabled=true").status_code == 403


def test_unreachable_keys_are_not_the_callers_fault(admin_auth):
    auth = ServiceAuth("http://127.0.0.1:9/certs", "i", "a")
    with pytest.raises(HTTPException) as failure:
        auth.claims(admin_auth.header("x")["Authorization"])
    assert failure.value.status_code == 503


def test_guard_opens_rests_and_recovers():
    guard = Guard("thing", failures=3, open_for=0.2, at_once=1)
    calls = []

    def fail():
        calls.append(1)
        raise httpx.ConnectError("refused")

    for _ in range(3):
        with pytest.raises(Unavailable):
            guard.call(fail)
    assert guard.open and len(calls) == 3
    with pytest.raises(Unavailable, match="resting"):
        guard.call(fail)
    assert len(calls) == 3, "an open breaker does not call"
    time.sleep(0.25)
    assert guard.call(lambda: "back") == "back" and not guard.open


def test_guard_refuses_a_call_too_many():
    guard = Guard("thing", failures=3, open_for=1, at_once=1)
    with pytest.raises(Unavailable, match="too many"):
        guard.call(lambda: guard.call(lambda: 1))
    assert guard.call(lambda: 2) == 2, "the slot was given back"


def test_feature_server_down_costs_five_calls_then_none(trained):
    _, _, out = trained
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500)

    features = FeatureServerClient(
        "http://fs", httpx.Client(transport=httpx.MockTransport(handler))
    )
    client = TestClient(create_app(_settings(out), feature_client=features))
    for i in range(12):
        assert _route(client, f"p-{i}")["mode"] == "bandit"
    assert len(calls) == 5
    assert 'corridor_breaker_open{service="feature-server"} 1.0' in client.get("/metrics").text
    assert isinstance(SharedHealth(features, HealthMonitor()).lookup(["a"])["a"].score(), float)


def test_a_slow_llm_does_not_hold_up_a_payout():
    def slow(request):
        time.sleep(0.3)
        content = '{"iso_code": "AC04", "confidence": 0.9}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    n = VllmNormaliser(
        "http://vllm",
        "m",
        client=httpx.Client(transport=httpx.MockTransport(slow)),
        answer_within=0.05,
    )
    assert n.normalise("Konto geschlossen").source == "rules"
    time.sleep(0.5)
    assert n.normalise("Konto geschlossen").source == "llm", "the late answer was kept"


def test_a_switch_reaches_every_replica(trained, admin_auth, redis_url, store):
    _, _, out = trained
    settings = _settings(out, redis_url=redis_url, **admin_auth.settings)
    header = admin_auth.header("route-admin", "route-caller")

    def replica():
        candidate = NeuralLinearPolicy.load(out / "policy.npz")
        candidate.version = "bandit-next"
        switches = RedisSwitches(connect(redis_url), Switches(), max_age=0)
        app = create_app(settings, candidate=candidate, switches=switches)
        return TestClient(app, headers=header)

    one, two = replica(), replica()
    assert one.post("/v1/admin/kill-switch?enabled=true").json() == {"kill_switch": True}
    assert _route(two)["mode"] == "kill-switch"
    one.post("/v1/admin/kill-switch?enabled=false")
    one.post("/v1/admin/rollout", json={"mode": "canary", "canary_percent": 100})
    assert _route(two)["mode"] == "canary"
    one.post("/v1/admin/rollout/promote")
    info = two.get("/v1/policy").json()
    assert info["version"] == "bandit-next" and info["candidate_version"] is None
    late = replica()
    assert late.get("/v1/policy").json()["version"] == "bandit-next", "also after a restart"
    default = TestClient(create_app(settings), headers=header)
    fx = default.post("/v1/fx/forecast", json={"context": CONTEXT, "candidates": CANDIDATES})
    assert fx.json()["live"] is True and set(fx.json()["forecasts"]) == {
        "atlas-swift",
        "harbor-swift",
        "summit-sepa",
    }
    assert default.get("/v1/partners/health").json() == []
    assert default.get("/v1/policy").json()["rollout"]["mode"] == "off"


def test_without_redis_the_last_switches_stay_and_changes_are_refused(trained, admin_auth, store):
    class Down:
        def hgetall(self, key):
            raise redis.ConnectionError("down")

        def hset(self, *args, **kwargs):
            raise redis.ConnectionError("down")

    now = [0.0]
    switches = RedisSwitches(store, Switches(kill_switch=True), max_age=1, clock=lambda: now[0])
    assert switches.read().kill_switch is True, "the start value counts until someone changes it"
    store.hset(KEY, "kill_switch", 0)
    assert switches.read().kill_switch is True, "read at most once a second"
    now[0] = 1.5
    assert switches.read().kill_switch is False
    switches.client = Down()
    now[0] = 9
    assert switches.read().kill_switch is False
    _, _, out = trained
    client = TestClient(
        create_app(_settings(out, **admin_auth.settings), switches=switches),
        headers=admin_auth.header("route-admin"),
    )
    refused = client.post("/v1/admin/kill-switch?enabled=true")
    assert refused.status_code == 503 and "nothing was changed" in refused.json()["detail"]


@pytest.fixture
def private_redis(tmp_path):
    """A Redis behind TLS, with a certificate from an authority that nobody knows."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "private")])
    now = datetime.now(UTC)
    names = x509.SubjectAlternativeName(
        [x509.DNSName("localhost"), x509.IPAddress(ip_address("127.0.0.1"))]
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(names, critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    own_ca = tmp_path / "ca.crt"
    own_ca.write_bytes(certificate.public_bytes(pem))
    private = serialization.PrivateFormat.PKCS8
    (tmp_path / "tls.key").write_bytes(
        key.private_bytes(pem, private, serialization.NoEncryption())
    )
    tmp_path.chmod(0o755)
    for file in tmp_path.iterdir():
        file.chmod(0o644)
    command = (
        "redis-server --port 0 --tls-port 6379 --tls-auth-clients no "
        "--tls-cert-file /tls/ca.crt --tls-key-file /tls/tls.key"
    )
    box = DockerContainer("redis:8-alpine").with_volume_mapping(str(tmp_path), "/tls", "ro")
    with (
        box.with_command(command)
        .with_exposed_ports(6379)
        .waiting_for(LogMessageWaitStrategy("Ready to accept connections"))
    ):
        yield f"127.0.0.1:{box.get_exposed_port(6379)}", own_ca


def test_a_redis_with_its_own_certificate_authority(private_redis, monkeypatch):
    address, own_ca = private_redis
    with pytest.raises(redis.ConnectionError, match="certificate"):
        connect(f"rediss://{address}").ping()
    monkeypatch.setenv("REDIS_CA_CERT", str(own_ca))
    assert connect(f"rediss://{address}").ping()
    # Feast gets the same file inside its connection string.
    _, settings = RedisOnlineStore._parse_connection_string(
        f"{address},ssl=true,ssl_ca_certs={own_ca}"
    )
    host, port = address.split(":")
    assert redis.Redis(host=host, port=int(port), **settings).ping()
