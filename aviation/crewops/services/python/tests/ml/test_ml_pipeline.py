"""Dataset building, training, backtest, metrics, the promotion gate and MLflow logging."""

# Author: Animesh Kumar Dubey
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from crewops.ml import tracking
from crewops.ml.backtest import backtest, winners
from crewops.ml.dataset import SPLITS_2013, build_dataset
from crewops.ml.gate import promotion_gate
from crewops.ml.metrics import paired_bootstrap, pinball_rows, quantile_metrics, report
from crewops.ml.synthetic import synthetic_network
from crewops.ml.train import TrainConfig, graph_loss, train_all, train_gnn


def test_synthetic_network_shape():
    legs, weather = synthetic_network(days=2, tails=3, legs_per_day=4)
    assert len(legs) == 2 * 3 * 4 and legs.sched_dep.is_monotonic_increasing
    assert (legs.act_dep >= legs.sched_dep - pd.Timedelta(minutes=10)).all()
    assert set(weather.station) == {"EWR", "JFK", "LGA"}


def test_dataset_splits_by_month(tiny_ds, splits):
    assert set(tiny_ds.frames) == {"train", "val", "calib", "test"}
    for name, months in splits.items():
        frame = tiny_ds.frames[name]
        assert set(pd.to_datetime(frame.service_date.astype(str)).dt.month) == set(months)
    assert tiny_ds.meta["rows"]["train"] == len(tiny_ds.frames["train"])
    # normalisation comes from the training rows only
    assert tiny_ds.encoder.mean["origin_recent_mean"] == pytest.approx(
        tiny_ds.frames["train"].origin_recent_mean.mean()
    )
    assert len(tiny_ds.graphs("val")) == tiny_ds.frames["val"].service_date.nunique()
    assert tiny_ds.graphs("val") is tiny_ds.graphs("val")  # cached


def test_dataset_fraction_and_errors(tiny_data, splits):
    legs, weather = tiny_data
    ds = build_dataset(legs, weather, splits, train_fraction=0.5, seed=1)
    assert ds.meta["train_days"] == 2 and ds.meta["train_days_available"] == 3
    with pytest.raises(ValueError, match="missing"):
        build_dataset(legs, weather, {"train": [1]})
    with pytest.raises(ValueError, match="no training rows"):
        build_dataset(legs, weather, {"train": [9], "val": [2], "calib": [3], "test": [4]})
    assert SPLITS_2013["test"] == [11, 12]


def test_metrics_by_hand():
    pred = np.array([[0.0, 5.0, 10.0], [0.0, 5.0, 10.0]])
    y = np.array([5.0, 20.0])
    m = quantile_metrics(pred, y)
    assert m["mae_p50"] == 7.5 and m["coverage_80"] == 0.5 and m["width_80"] == 10
    assert m["pinball_p50"] == pytest.approx((0 + 7.5) / 2)
    assert m["pinball"] == pytest.approx(np.mean([m["pinball_p10"], m["pinball_p50"], m["pinball_p90"]]))
    assert quantile_metrics(pred, np.array([np.nan, np.nan])) == {"n": 0}
    r = report(pred, y, np.array([120, 240]))
    assert set(r["by_horizon"]) == {"120", "240"} and r["by_horizon"]["120"]["coverage_80"] == 1.0


def test_pinball_rows_and_paired_bootstrap():
    pred = np.array([[0.0, 1.0, 2.0], [0.0, 1.0, 2.0]])
    np.testing.assert_allclose(pinball_rows(pred, np.array([1.0, 1.0])), [0.2 / 3, 0.2 / 3])
    rng = np.random.default_rng(0)
    days = np.repeat(np.arange(30), 20)
    a = rng.normal(1.0, 0.1, 600)
    better = paired_bootstrap(a - 0.5, a, days, n_boot=500)
    assert better["ci_high"] < 0 and better["share_a_better"] == 1.0 and better["groups"] == 30
    same = paired_bootstrap(a + rng.normal(0, 0.1, 600), a, days, n_boot=500)
    assert same["ci_low"] < 0 < same["ci_high"]


def test_train_gnn_stops_early_or_on_budget(tiny_ds, tiny_cfg):
    model, rep = train_gnn(tiny_ds, replace(tiny_cfg, max_epochs=6, patience=1, lr=0.5))
    assert rep["stopped"] in {"early_stopping", "max_epochs"} and rep["epochs_run"] <= 6
    assert rep["best_val_pinball"] == pytest.approx(graph_loss(model, tiny_ds.graphs("val")), rel=1e-4)
    _, rep = train_gnn(tiny_ds, replace(tiny_cfg, max_epochs=5, max_minutes=0.0))
    assert rep["stopped"] == "time_budget" and rep["epochs_run"] == 1
    assert np.isnan(graph_loss(model, []))
    unlabelled = tiny_ds.graphs("val")[0].clone()
    unlabelled["leg"].y_mask[:] = False
    assert np.isnan(graph_loss(model, [unlabelled]))


def test_train_without_validation_rows(tiny_data, tiny_cfg):
    legs, weather = tiny_data
    ds = build_dataset(legs, weather, {"train": [1], "val": [7], "calib": [7], "test": [4]})
    for graph in ds.graphs("train")[:1]:
        graph["leg"].y_mask[:] = False  # an unlabelled day is skipped
    bundle, rep = train_all(ds, replace(tiny_cfg, max_epochs=1, hgb_max_rows=50))
    assert rep["hgb_rows"] == 50 and not bundle.conformal
    assert np.isfinite(rep["gnn"]["best_val_pinball"])


def test_train_all_and_backtest(tiny_bundle, tiny_ds):
    assert set(tiny_bundle.conformal) == {"gnn", "propagation", "hgb"}
    assert tiny_bundle.meta["data"]["splits"]["test"] == [4]
    res = backtest(tiny_bundle, tiny_ds, splits=("test", "val"))
    assert set(res["models"]) == {"gnn", "propagation", "hgb"}
    assert res["months"] == [4] and set(res["splits"]) == {"test", "val"}
    for model in res["models"].values():
        assert set(model["calibrated"]["by_horizon"]) == {"120", "240", "360"}
        assert 0 <= model["calibrated"]["overall"]["coverage_80"] <= 1
    assert res["winners"]["overall"] in res["models"]
    comp = res["comparisons"]["gnn-hgb"]
    assert comp["ci_low"] <= comp["mean_diff"] <= comp["ci_high"] and set(res["comparisons"]) == {
        "gnn-hgb",
        "gnn-propagation",
    }
    assert winners({}) == {}
    bare = replace(tiny_bundle, gnn=None, hgb=None, conformal={})
    only = backtest(bare, tiny_ds)
    assert set(only["models"]) == {"propagation"}
    assert only["models"]["propagation"]["calibrated"] == only["models"]["propagation"]["raw"]
    assert only["comparisons"] == {}


def _results(gnn, prop, hgb, cov=0.8):
    def block(p, c):
        m = {"pinball": p, "coverage_80": c}
        return {"calibrated": {"overall": m, "by_horizon": {"120": m, "240": m, "360": m}}}

    return {"models": {"gnn": block(gnn, cov), "propagation": block(prop, 0.8), "hgb": block(hgb, 0.8)}}


def test_promotion_gate():
    assert promotion_gate(_results(4.0, 5.0, 4.5)).passed
    worse = promotion_gate(_results(4.6, 5.0, 4.5))
    assert not worse.passed and any("hgb" in r for r in worse.reasons)
    assert len(worse.reasons) == 4  # overall and three horizons
    cov = promotion_gate(_results(4.0, 5.0, 4.5, cov=0.70))
    assert not cov.passed and all("coverage" in r for r in cov.reasons)
    assert promotion_gate(_results(4.0, 5.0, 4.5, cov=0.85)).passed  # the edge counts as inside
    assert len(promotion_gate(_results(4.6, 5.0, 4.5), per_horizon=False).reasons) == 1
    assert not promotion_gate(_results(4.0, 5.0, 4.5), candidate="other").passed
    missing = _results(4.0, 5.0, 4.5)
    del missing["models"]["hgb"]
    assert not promotion_gate(missing).passed
    assert promotion_gate(_results(4.0, 5.0, 4.5)).to_dict()["passed"] is True


def test_tracking_logs_metrics_and_artifacts(tmp_path):
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder" / "a.txt").write_text("a")
    (tmp_path / "b.json").write_text("{}")
    flat = tracking.flatten({"test": {"gnn": {"overall": {"pinball": 1.5, "n": 3}, "flag": True, "name": "x"}}})
    assert flat == {"test.gnn.overall.pinball": 1.5, "test.gnn.overall.n": 3.0}
    run_id = tracking.log_run(
        tmp_path / "mlruns",
        "unit",
        {"lr": 0.1},
        {"carrier=UA.x": 1.0},
        artifacts=[tmp_path / "folder", tmp_path / "b.json", tmp_path / "missing"],
        tags={"stage": "test"},
    )
    import mlflow

    run = mlflow.get_run(run_id)
    assert run.data.params["lr"] == "0.1" and run.data.metrics["carrier_UA.x"] == 1.0
    assert run.data.tags["stage"] == "test"
    names = {a.path for a in mlflow.MlflowClient().list_artifacts(run_id)}
    assert names == {"folder", "b.json"}
    with pytest.raises(ValueError, match="artifacts"):
        tracking.configure(tmp_path / "artifacts" / "mlruns")


def test_a_run_goes_to_the_tracking_server_when_one_is_set(tmp_path, monkeypatch):
    server = (tmp_path / "server-store").as_uri()
    monkeypatch.setenv("MLFLOW_TRACKING_URI", server)
    run_id = tracking.log_run(tmp_path / "mlruns", "unit", {"lr": 0.1}, {"m": 1.0})
    import mlflow

    assert mlflow.MlflowClient(tracking_uri=server).get_run(run_id).data.params["lr"] == "0.1"
    assert not (tmp_path / "mlruns").exists()


def test_train_config_maps_to_model_config():
    cfg = TrainConfig(hidden=32, heads=4, layers=1).gnn_config(leg_dim=10)
    assert (cfg.leg_dim, cfg.hidden, cfg.heads, cfg.layers) == (10, 32, 4, 1)
