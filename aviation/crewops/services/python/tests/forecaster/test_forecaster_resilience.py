# Author: Animesh Kumar Dubey
"""MLflow (the model registry) down: baseline forecasts, no hammering while the breaker is open, and the model
comes in by itself once the registry is back."""
from fastapi.testclient import TestClient

from crewops.common.resilience import BreakerState, CircuitBreaker, Retry
from crewops.forecaster.bundle import ModelBundle
from crewops.forecaster.service import Forecaster, ForecastRequest, build_default, create_app, transient_load_error


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Registry:
    """Stands in for MLflow: down (connection refused) until `up` is set."""

    def __init__(self, bundle_dir):
        self.bundle_dir = bundle_dir
        self.up = False
        self.calls = 0

    def load(self, uri):
        self.calls += 1
        if not self.up:
            raise ConnectionError("mlflow: connection refused")
        return ModelBundle.load(self.bundle_dir)


def test_mlflow_down_gives_baseline_then_recovers(bundle_dir, request_body):
    body, later = request_body
    clock, registry = Clock(), Registry(bundle_dir)
    breaker = CircuitBreaker("model-registry", failure_threshold=2, reset_timeout=60, clock=clock)
    service = Forecaster("models:/delay-gnn@champion", loader=registry.load, breaker=breaker,
                         retry=Retry(max_attempts=2, retry_on=(), retry_if=transient_load_error,
                                     sleep=lambda s: None))
    assert registry.calls == 2 and breaker.state is BreakerState.OPEN and not service.ready()
    client = TestClient(create_app(forecaster=service))
    assert client.get("/health/ready").status_code == 503
    out = client.post("/forecast", json=body).json()["forecast"]
    assert out["baseline"] is True and out["model_version"] == "propagation-baseline"
    assert len(out["forecasts"]) == 3 * later
    client.post("/forecast", json=body)
    assert registry.calls == 2  # open breaker: MLflow is not asked again during the cool-down
    health = client.get("/health/breakers").json()
    assert health["status"] == "DEGRADED" and health["breakers"][0]["name"] == "model-registry"

    clock.now = 61  # half-open: the next request makes one trial load, which still fails
    client.post("/forecast", json=body)
    assert registry.calls == 3 and breaker.state is BreakerState.OPEN

    registry.up = True
    clock.now = 122
    out = client.post("/forecast", json=body).json()["forecast"]
    assert out["baseline"] is False and out["model_version"] == "delay-gnn-test"
    assert client.get("/health/ready").status_code == 200 and breaker.state is BreakerState.CLOSED
    assert not service.maybe_reload()  # nothing left to reload


def test_reload_skips_when_another_request_is_loading(bundle_dir):
    registry = Registry(bundle_dir)
    service = Forecaster("models:/delay-gnn@champion", loader=registry.load,
                         retry=Retry(max_attempts=1, retry_on=()))
    service.registry_breaker.reset()
    service._reload_lock.acquire()
    try:
        assert service.maybe_reload() is False
    finally:
        service._reload_lock.release()
    assert service.breakers == [service.registry_breaker]


def test_load_timeout_and_transient_detection(monkeypatch):
    import time

    service = Forecaster("models:/slow", loader=lambda uri: time.sleep(1), load_timeout_s=0.05,
                         retry=Retry(max_attempts=1, retry_on=()))
    assert not service.ready() and service.load_failed
    assert transient_load_error(TimeoutError()) and transient_load_error(type("ReadTimeoutX", (Exception,), {})())
    assert not transient_load_error(FileNotFoundError())
    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    monkeypatch.delenv("MODEL_URI", raising=False)
    assert TestClient(build_default()).get("/model").json()["baseline"] is True
    assert ForecastRequest  # imported for the service module's public surface
