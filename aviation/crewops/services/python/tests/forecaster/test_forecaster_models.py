"""DelayGNN, the baselines, conformal calibration and model bundles."""
# Author: Animesh Kumar Dubey
import numpy as np
import pandas as pd
import pytest
import torch

from crewops.forecaster.baselines import DEFAULT_OFFSETS, HGBBaseline, PropagationBaseline
from crewops.forecaster.bundle import ModelBundle, load_bundle, resolve_uri
from crewops.forecaster.conformal import ConformalAdjuster
from crewops.forecaster.model import QUANTILES, DelayGNN, GNNConfig, pinball_loss
from crewops.graph.features import LEG_NUMERIC, normalise_legs, to_minutes
from crewops.ml import tracking


def test_pinball_loss_matches_hand_value():
    pred = torch.tensor([[0.0, 1.0, 2.0]])
    y = torch.tensor([1.0])
    # q=0.1: diff 1 -> 0.1; q=0.5: 0; q=0.9: diff -1 -> 0.1
    assert float(pinball_loss(pred, y)) == pytest.approx(0.2 / 3)


def test_gnn_outputs_ordered_quantiles_and_learns(tiny_ds):
    torch.manual_seed(0)
    graph = tiny_ds.graphs("train")[0]
    model = DelayGNN(GNNConfig(leg_dim=graph["leg"].x.shape[1], ah_dim=graph["airport_hour"].x_seq.shape[2],
                               hidden=16, heads=2))
    out = model(graph)
    assert out.shape == (graph["leg"].num_nodes, 3)
    assert (out[:, 0] <= out[:, 1]).all() and (out[:, 1] <= out[:, 2]).all()
    opt = torch.optim.Adam(model.parameters(), lr=1e-2)
    first = float(pinball_loss(model(graph) / 60, graph["leg"].y / 60))
    for _ in range(30):
        loss = pinball_loss(model(graph) / 60, graph["leg"].y / 60)
        opt.zero_grad()
        loss.backward()
        opt.step()
    assert float(loss) < first


def test_gnn_without_airport_nodes_and_bad_heads(tiny_ds):
    graph = tiny_ds.graphs("train")[0].clone()
    graph["airport_hour"].x_seq = graph["airport_hour"].x_seq[:0]
    graph["airport_hour", "informs", "leg"].edge_index = graph["airport_hour", "informs", "leg"].edge_index[:, :0]
    graph["airport_hour", "informs", "leg"].edge_attr = graph["airport_hour", "informs", "leg"].edge_attr[:0]
    model = DelayGNN(GNNConfig(graph["leg"].x.shape[1], graph["airport_hour"].x_seq.shape[2], hidden=8, heads=2))
    model.eval()
    assert torch.isfinite(model(graph)).all()
    with pytest.raises(ValueError):
        DelayGNN(GNNConfig(4, 4, hidden=9, heads=2))


def test_propagation_baseline(tiny_ds):
    train = tiny_ds.frames["train"]
    base = PropagationBaseline().fit(train)
    assert set(base.offsets) == {120, 240, 360}
    pred = base.predict(train)
    assert (np.diff(pred, axis=1) >= 0).all()
    resid = train.y.to_numpy() - train.prop_point.to_numpy()
    h = train.horizon_min.to_numpy() == 120
    assert pred[h, 1] - train.prop_point.to_numpy()[h] == pytest.approx(np.quantile(resid[h], 0.5))
    again = PropagationBaseline.from_dict(base.to_dict())
    np.testing.assert_allclose(again.predict(train), pred)
    unfitted = PropagationBaseline().predict(train.iloc[:1])
    assert unfitted[0, 1] == pytest.approx(train.prop_point.iloc[0] + DEFAULT_OFFSETS[1])
    assert PropagationBaseline().fit(train.assign(y=np.nan)).offsets == {}


def test_hgb_baseline(tiny_ds):
    train = tiny_ds.frames["train"]
    x, y = tiny_ds.encoder.tabular(train), train.y.to_numpy(dtype=float)
    with pytest.raises(RuntimeError):
        HGBBaseline().predict(x)
    y_nan = y.copy()
    y_nan[:5] = np.nan
    model = HGBBaseline(max_iter=15).fit(x, y_nan)
    pred = model.predict(x)
    assert pred.shape == (len(x), 3) and (np.diff(pred, axis=1) >= 0).all()
    assert len(model.models) == len(QUANTILES)


def test_conformal_hits_target_and_never_crosses():
    rng = np.random.default_rng(0)
    y = rng.normal(0, 10, 4000)
    horizons = np.repeat([120, 240], 2000)
    narrow = np.stack([np.full(4000, -2.0), np.zeros(4000), np.full(4000, 2.0)], axis=1)
    adj = ConformalAdjuster(0.8).fit(narrow, y, horizons)
    cal = adj.apply(narrow, horizons)
    cover = np.mean((y >= cal[:, 0]) & (y <= cal[:, 2]))
    assert 0.79 <= cover <= 0.82
    wide = np.stack([np.full(4000, -100.0), np.zeros(4000), np.full(4000, 100.0)], axis=1)
    adj_wide = ConformalAdjuster(0.8).fit(wide, y, horizons)
    assert adj_wide.offsets[120] < 0  # narrows an interval that is too wide
    shrunk = adj_wide.apply(np.array([[-1.0, 0.0, 1.0]]), np.array([120]))
    assert shrunk[0, 0] <= shrunk[0, 1] <= shrunk[0, 2]
    again = ConformalAdjuster.from_dict(adj.to_dict())
    assert again.offsets == adj.offsets and again.target == 0.8
    np.testing.assert_allclose(adj.apply(narrow[:1], np.array([360])), narrow[:1])  # unknown horizon: unchanged


def test_bundle_round_trip_and_errors(tiny_bundle, bundle_dir, tiny_ds):
    test = tiny_ds.frames["test"]
    loaded = ModelBundle.load(bundle_dir)
    assert loaded.version == "delay-gnn-test" and set(loaded.conformal) == {"gnn", "propagation", "hgb"}
    for name in ("gnn", "propagation", "hgb"):
        a = tiny_bundle.predict(name, test, tiny_ds.table)
        b = loaded.predict(name, test, tiny_ds.table)
        np.testing.assert_allclose(a, b, rtol=1e-5, atol=1e-4)
        assert (np.diff(b, axis=1) >= -1e-9).all()
    raw = loaded.predict("gnn", test, tiny_ds.table, calibrated=False)
    assert raw.shape == (len(test), 3)
    with pytest.raises(ValueError):
        loaded.predict("gnn", test)
    with pytest.raises(ValueError):
        loaded.predict("nope", test)
    bare = ModelBundle(encoder=loaded.encoder)
    assert bare.version == "unversioned"
    with pytest.raises(RuntimeError):
        bare.predict("gnn", test, tiny_ds.table)
    with pytest.raises(RuntimeError):
        bare.predict("hgb", test)
    path = bare.save(bundle_dir.parent / "bare")
    assert ModelBundle.load(path).gnn is None and ModelBundle.load(path).hgb is None
    assert load_bundle(f"file://{bundle_dir}").version == "delay-gnn-test"


def test_resolve_mlflow_uri(bundle_dir, tmp_path):
    run_id = tracking.log_run(tmp_path / "mlruns", "bundle", {"a": 1}, {"m": 1.0}, artifacts=[bundle_dir])
    local = resolve_uri(f"runs:/{run_id}/{bundle_dir.name}")
    assert ModelBundle.load(local).version == "delay-gnn-test"
    assert resolve_uri("/x/y") == resolve_uri("file:///x/y")


def test_graph_predictions_do_not_use_the_future(tiny_bundle, tiny_data):
    """End to end: scrambling everything after a cut never changes a forecast made at or before it."""
    legs, weather = tiny_data
    legs = normalise_legs(legs)
    enc = tiny_bundle.encoder
    frame = enc.leg_features(legs, weather)
    cut = float(np.quantile(frame.t_min, 0.4))
    table = enc.airport_hours(legs, weather, frame.t_min.min() - 600, frame.t_min.max())
    before = tiny_bundle.predict("gnn", frame, table)
    rng = np.random.default_rng(5)
    late = to_minutes(legs.act_dep) > cut
    legs.loc[late, "act_dep"] = legs.loc[late, "act_dep"] + pd.to_timedelta(rng.integers(1, 300, late.sum()), "m")
    legs.loc[late, "dep_delay"] = (legs.loc[late, "act_dep"] - legs.loc[late, "sched_dep"]) / pd.Timedelta(minutes=1)
    late_w = to_minutes(weather.observed_at) > cut
    weather = weather.copy()
    weather.loc[late_w, "wind_kt"] = 60.0
    frame2 = enc.leg_features(legs, weather)
    table2 = enc.airport_hours(legs, weather, frame.t_min.min() - 600, frame.t_min.max())
    after = tiny_bundle.predict("gnn", frame2, table2)
    known = (frame.t_min <= cut).to_numpy()
    np.testing.assert_allclose(before[known], after[known], rtol=1e-4, atol=1e-3)
    assert not np.allclose(frame.loc[~known, LEG_NUMERIC].fillna(0), frame2.loc[~known, LEG_NUMERIC].fillna(0))
