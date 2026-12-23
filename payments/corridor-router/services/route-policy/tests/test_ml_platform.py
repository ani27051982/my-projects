# Author: Animesh Kumar Dubey
"""FX forecaster, calibration, ONNX Runtime serving, rollout and shared health."""

import json
from dataclasses import replace

import httpx
import numpy as np
import pytest

from app import fx
from app.features import FEATURE_DIM, encode_candidates
from app.guardrails import choose_route
from app.health import HealthMonitor, RouteHealth
from app.kafka import consumer_config
from app.online_features import FeatureServerClient, SharedHealth
from app.onnx_export import build_model, export
from app.onnx_runtime import OnnxNetwork
from app.policy import NeuralLinearPolicy
from app.rollout import Rollout, bucket
from app.simulator import ROUTES, CorridorSimulator, fx_spread_bps
from app.train import calibration_metrics, spread_history, train_forecaster


def test_spread_varies_and_forecaster_beats_the_table(tmp_path, eur_context, eur_routes):
    night = eur_context.__class__("INR-EUR", 2500.0, 7, True)
    assert fx_spread_bps(night, ROUTES["summit-sepa"]) > fx_spread_bps(
        eur_context, ROUTES["summit-sepa"]
    )
    big = eur_context.__class__("INR-AED", 50_000.0, 12, False)
    assert fx_spread_bps(big, ROUTES["orbit-wallet"]) == 55.0 + 14.0 - 6.0
    assert CorridorSimulator(seed=1).sample_spread(eur_context, ROUTES["atlas-swift"]) >= 0
    model = train_forecaster(800, seed=5, version="fx-test")
    assert model.metrics["mae_bps"] < model.metrics["published_table_mae_bps"]
    out = model.forecast(eur_context, eur_routes)
    assert set(out) == {r.route_id for r in eur_routes}
    assert all(f.p90 >= f.p50 >= 0 for f in out.values())
    model.save(tmp_path / "fx.joblib")
    again = fx.FxSpreadForecaster.load(tmp_path / "fx.joblib")
    assert again.version == "fx-test" and again.forecast(eur_context, eur_routes) == out
    assert out["atlas-swift"].as_dict().keys() == {"p50_bps", "p90_bps"}


def test_published_table_fallback(eur_context, eur_routes):
    table = fx.FxSpreadForecaster()
    out = table.forecast(eur_context, eur_routes)
    assert out["atlas-swift"].p50 == fx.PUBLISHED_SPREAD_BPS["atlas-bank"]
    assert table.predict_rows([]) == []
    odd = eur_routes[0].__class__("x", "unknown", "NEW_RAIL", 1, 1, 1)
    assert table.forecast(eur_context, [odd])["x"].p50 == fx.DEFAULT_SPREAD_BPS
    pairs, spreads = spread_history(30, seed=2)
    assert len(pairs) == len(spreads) and fx.evaluate(table, pairs, spreads)["p90_coverage"] >= 0
    assert fx.spread_features(eur_context.__class__("XXX-YYY", 1.0, 0, True), odd).sum() > 0


def test_spread_is_a_feature(eur_context, eur_routes):
    x = encode_candidates(eur_context, eur_routes, spread={"atlas-swift": 80.0})
    assert x.shape == (3, FEATURE_DIM)
    assert x[0, -1] == pytest.approx(0.8) and x[1, -1] == pytest.approx(0.4)


def test_calibration(trained, eur_context, eur_routes):
    policy, report, _ = trained
    assert "cal_x" in policy.weights
    assert report["calibration"]["calibrated"]["ece"] >= 0
    raw = policy.raw_success(encode_candidates(eur_context, eur_routes))
    assert np.all((raw > 0) & (raw < 1))
    bare = NeuralLinearPolicy(
        {k: v for k, v in policy.weights.items() if not k.startswith("cal_")},
        policy.posterior_mean,
        policy.posterior_cov,
        policy.noise_var,
        "v",
    )
    assert np.allclose(bare.calibrate(raw), raw)
    m = calibration_metrics(np.array([0.9, 0.1]), np.array([1.0, 0.0]))
    assert m["brier"] == pytest.approx(0.01) and m["ece"] == pytest.approx(0.1)


def test_onnx_matches_numpy(trained, tmp_path, eur_context, eur_routes):
    policy, _, out = trained
    assert (out / "policy.onnx").exists()
    path = export(policy, tmp_path / "net.onnx")
    net = OnnxNetwork(path)
    x = encode_candidates(eur_context, eur_routes)
    for a, b in zip(policy.forward(x), net.run(x), strict=True):
        assert np.allclose(a, b, atol=1e-5)
    onnx_policy = NeuralLinearPolicy.load(out / "policy.npz")
    onnx_policy.backend = net
    assert np.allclose(onnx_policy.predict(x).p_success, policy.predict(x).p_success, atol=1e-5)
    assert build_model(policy).graph.name == "corridor_route_net"


def test_rollout_modes(trained, eur_context, eur_routes):
    policy, _, _ = trained
    candidate = NeuralLinearPolicy.load(trained[2] / "policy.npz")
    candidate.version = "candidate-v2"
    rollout = Rollout()
    with pytest.raises(ValueError):
        rollout.configure("blue-green")
    with pytest.raises(ValueError):
        rollout.configure("canary", 101)
    assert bucket("p1#1") == bucket("p1#3") and 0 <= bucket("abc") < 100

    rollout.configure("shadow")
    choice = choose_route(
        eur_context,
        eur_routes,
        "p-9",
        policy,
        HealthMonitor(),
        candidate=candidate,
        rollout=rollout,
    )
    assert choice.shadow["policy_version"] == "candidate-v2" and choice.mode == "bandit"
    assert rollout.as_dict()["stats"]["shadow_decisions"] == 1

    rollout.configure("canary", 100)
    choice = choose_route(
        eur_context,
        eur_routes,
        "p-9#2",
        policy,
        HealthMonitor(),
        candidate=candidate,
        rollout=rollout,
    )
    assert choice.mode == "canary" and choice.policy_version == "candidate-v2"
    rollout.configure("canary", 0)
    choice = choose_route(
        eur_context,
        eur_routes,
        "p-9",
        policy,
        HealthMonitor(),
        candidate=candidate,
        rollout=rollout,
    )
    assert choice.mode == "bandit" and rollout.stats.champion_decisions == 1
    assert rollout.as_dict()["stats"]["shadow_agreement_rate"] is None


def _feast_transport(store: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == "/push":
            df = body["df"]
            store[df["route_id"][0]] = {k: v[0] for k, v in df.items()}
            return httpx.Response(200, json=None)
        ids = body["entities"]["route_id"]
        names = ["route_id", "success_ewma", "cusum", "state_code", "observations", "updated_at"]
        results = [{"values": ids}] + [
            {"values": [store.get(r, {}).get(n) for r in ids]} for n in names[1:]
        ]
        return httpx.Response(200, json={"metadata": {"feature_names": names}, "results": results})

    return httpx.MockTransport(handler)


def test_shared_health_through_feast():
    store: dict = {}
    client = FeatureServerClient("http://fs/", httpx.Client(transport=_feast_transport(store)))
    client.push(
        RouteHealth("atlas-swift", observations=30, success_ewma=0.3, cusum=5, state="down")
    )
    local = HealthMonitor()
    shared = SharedHealth(client, local)
    view = shared.lookup(["atlas-swift", "summit-sepa"])
    assert view["atlas-swift"].state == "down" and view["summit-sepa"].state == "ok"
    broken = FeatureServerClient(
        "http://fs", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    )
    local.record("x", False, 1)
    assert SharedHealth(broken, local).lookup(["x"])["x"].observations == 1


def test_consumer_config_for_managed_kafka():
    plain = consumer_config("k:9092", "g", {})
    assert plain["security.protocol"] == "PLAINTEXT" and "sasl.username" not in plain
    sasl = consumer_config(
        "k:9093",
        "g",
        {
            "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
            "KAFKA_SASL_USERNAME": "$ConnectionString",
            "KAFKA_SASL_PASSWORD": "secret",
        },
    )
    assert sasl["sasl.mechanism"] == "PLAIN" and sasl["sasl.username"] == "$ConnectionString"
    assert consumer_config("k", "g")["group.id"] == "g"


class _Health:
    """Routes that are down since a given time."""

    def __init__(self, **down_since):
        self.down_since = down_since

    def lookup(self, route_ids):
        return {
            r: RouteHealth(r, 50, 0.1, state="down", updated_at=self.down_since[r.split("-")[0]])
            if r.split("-")[0] in self.down_since
            else RouteHealth(r)
            for r in route_ids
        }


def _small_payouts(health, now, ctx, routes, policy, count=300, **kw):
    return [
        choose_route(ctx, routes, f"p-{i}", policy, health, clock=lambda: now, **kw)
        for i in range(count)
    ]


def test_a_down_route_is_probed_by_a_few_small_payouts_after_its_rest(
    trained, eur_context, eur_routes
):
    policy, _, _ = trained
    small = replace(eur_context, amount=400.0)
    health = _Health(atlas=1000.0, harbor=1050.0)
    resting = _small_payouts(health, 1030, small, eur_routes, policy)
    assert {c.route_id for c in resting} == {"summit-sepa"}
    rested = _small_payouts(health, 1065, small, eur_routes, policy)
    probes = [c for c in rested if c.mode == "probe"]
    assert 10 < len(probes) < 60 and {c.route_id for c in probes} == {"atlas-swift"}
    assert probes[0].propensities == {"atlas-swift": 1.0} and probes[0].explored
    both = _small_payouts(health, 1200, small, eur_routes, policy)
    assert {c.route_id for c in both if c.mode == "probe"} == {"atlas-swift", "harbor-swift"}
    large = _small_payouts(health, 1200, eur_context, eur_routes, policy)
    assert all(c.route_id == "summit-sepa" for c in large), "large payouts never test a partner"
    stopped = _small_payouts(health, 1200, small, eur_routes, policy, kill_switch=True)
    assert all(c.mode == "kill-switch" for c in stopped)


def test_when_every_route_is_down_they_are_all_tried(trained, eur_context, eur_routes):
    policy, _, _ = trained
    health = _Health(atlas=1000.0, harbor=1000.0, summit=1000.0)
    choice = choose_route(
        eur_context, eur_routes, "p", policy, health, exclude=frozenset({"summit-sepa"})
    )
    assert choice.route_id in ("atlas-swift", "harbor-swift") and choice.mode == "bandit"
    assert choice.dropped == [{"route_id": "summit-sepa", "reason": "already tried"}]
