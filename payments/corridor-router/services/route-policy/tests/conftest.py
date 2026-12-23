# Author: Animesh Kumar Dubey
import os

# MLflow must not send usage data from tests.
os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
os.environ.setdefault("DO_NOT_TRACK", "true")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from testcontainers.core.container import DockerContainer
from testcontainers.kafka import RedpandaContainer

from app.clickhouse import ClickHouse
from app.features import Context, Route
from app.policy import NeuralLinearPolicy
from app.shared_state import connect
from app.simulator import ROUTES
from app.train import run


@pytest.fixture(scope="session")
def trained(tmp_path_factory) -> tuple[NeuralLinearPolicy, dict, Path]:
    out = tmp_path_factory.mktemp("models")
    report = run(rows=1500, out_dir=out, seed=3, epochs=3)
    return NeuralLinearPolicy.load(out / "policy.npz"), report, out


@pytest.fixture
def eur_context() -> Context:
    return Context("INR-EUR", 2500.0, 10, True, "FAMILY", "GOLD")


@pytest.fixture
def eur_routes() -> list[Route]:
    return [ROUTES["atlas-swift"], ROUTES["harbor-swift"], ROUTES["summit-sepa"]]


def _reachable(probe, seconds: float = 60.0) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            probe()
            return
        except Exception:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.3)


@pytest.fixture(scope="session")
def redis_url():
    """A real Redis; the integration tests need Docker."""
    with DockerContainer("redis:8-alpine").with_exposed_ports(6379) as box:
        url = f"redis://{box.get_container_host_ip()}:{box.get_exposed_port(6379)}"
        _reachable(connect(url).ping)
        yield url


@pytest.fixture
def store(redis_url):
    client = connect(redis_url)
    client.flushall()
    return client


@pytest.fixture(scope="session")
def clickhouse_url():
    box = (
        DockerContainer("clickhouse/clickhouse-server:25.8")
        .with_env("CLICKHOUSE_PASSWORD", "test-only")
        .with_exposed_ports(8123)
    )
    with box:
        url = f"http://{box.get_container_host_ip()}:{box.get_exposed_port(8123)}"
        _reachable(lambda: httpx.get(f"{url}/ping").raise_for_status())
        yield url


@pytest.fixture
def clickhouse(clickhouse_url):
    db = ClickHouse(clickhouse_url, password="test-only", database="corridor_test")
    db._post("DROP DATABASE IF EXISTS corridor_test", database="default")
    db.create_tables()
    return db


@pytest.fixture(scope="session")
def kafka_server():
    with RedpandaContainer("redpandadata/redpanda:v24.3.8") as box:
        yield box.get_bootstrap_server()


@pytest.fixture(scope="session")
def database_url():
    """PostgreSQL with the payout API's own migrations, so both services agree on the tables."""
    box = (
        DockerContainer("postgres:16-alpine")
        .with_env("POSTGRES_PASSWORD", "test-only")
        .with_exposed_ports(5432)
    )
    with box:
        url = (
            f"postgresql://postgres:test-only@{box.get_container_host_ip()}"
            f":{box.get_exposed_port(5432)}/postgres"
        )
        _reachable(lambda: psycopg.connect(url).close())
        scripts = Path(__file__).parents[2] / "payout-api-java/src/main/resources/db/migration"
        with psycopg.connect(url) as conn:
            conn.execute("CREATE SCHEMA payouts")
            conn.execute("SET search_path TO payouts")
            for script in sorted(scripts.glob("V*.sql")):
                conn.execute(script.read_text())
        yield url


class StubIssuer:
    """Signs tokens the way Keycloak does and serves the public key over real HTTP."""

    issuer = "http://issuer/realms/corridor"

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        body = json.dumps({"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}).encode()

        class Keys(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - http.server naming
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Keys)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.settings = {
            "oidc_jwks_url": f"http://127.0.0.1:{self.server.server_port}/certs",
            "oidc_issuer": self.issuer,
        }

    def header(self, *roles: str, key=None, **changes) -> dict[str, str]:
        claims = {
            "iss": self.issuer,
            "aud": "route-policy",
            "exp": int(time.time()) + 300,
            "realm_access": {"roles": list(roles)},
            **changes,
        }
        token = jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": "k1"})
        return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def admin_auth():
    issuer = StubIssuer()
    yield issuer
    issuer.server.shutdown()
