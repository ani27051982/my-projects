"""Trains the graph model and both baselines on the same training months, then fits the conformal adjustment for
each on the calibration month. Early stopping and tuning use the validation month only."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import copy
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import numpy as np
import torch
from torch_geometric.loader import DataLoader

from crewops.forecaster.baselines import HGBBaseline, PropagationBaseline
from crewops.forecaster.bundle import ModelBundle
from crewops.forecaster.conformal import ConformalAdjuster
from crewops.forecaster.model import SCALE_MIN, DelayGNN, GNNConfig, pinball_loss
from crewops.graph.features import AIRPORT_NUMERIC
from crewops.ml.dataset import Dataset


@dataclass
class TrainConfig:
    hidden: int = 64
    heads: int = 2
    layers: int = 2
    dropout: float = 0.1
    lr: float = 2e-3
    weight_decay: float = 1e-5
    batch_days: int = 4
    max_epochs: int = 20
    patience: int = 4
    max_minutes: float = 8.0
    seed: int = 0
    threads: int = 4
    hgb_max_rows: int = 400_000
    hgb_max_iter: int = 300

    def gnn_config(self, leg_dim: int) -> GNNConfig:
        return GNNConfig(
            leg_dim=leg_dim,
            ah_dim=len(AIRPORT_NUMERIC),
            hidden=self.hidden,
            heads=self.heads,
            layers=self.layers,
            dropout=self.dropout,
        )


@torch.no_grad()
def graph_loss(model: DelayGNN, graphs: list, batch_days: int = 8) -> float:
    """Mean pinball loss in minutes over every labelled leg node of the graphs."""
    model.eval()
    total, count = 0.0, 0
    for batch in DataLoader(graphs, batch_size=batch_days, shuffle=False):
        mask = batch["leg"].y_mask
        if not mask.any():
            continue
        pred = model(batch)[mask]
        total += float(pinball_loss(pred, batch["leg"].y[mask])) * int(mask.sum())
        count += int(mask.sum())
    return total / count if count else float("nan")


def train_gnn(ds: Dataset, cfg: TrainConfig) -> tuple[DelayGNN, dict]:
    torch.manual_seed(cfg.seed)
    np.random.seed(cfg.seed)
    torch.set_num_threads(cfg.threads)
    train_graphs, val_graphs = ds.graphs("train"), ds.graphs("val")
    model = DelayGNN(cfg.gnn_config(len(ds.encoder.feature_names())))
    opt = torch.optim.AdamW(model.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, mode="min", factor=0.5, patience=1)
    loader = DataLoader(
        train_graphs, batch_size=cfg.batch_days, shuffle=True, generator=torch.Generator().manual_seed(cfg.seed)
    )
    best_state, best_val, best_epoch, bad = copy.deepcopy(model.state_dict()), float("inf"), 0, 0
    history: list[dict] = []
    started = time.perf_counter()
    stopped = "max_epochs"
    for epoch in range(1, cfg.max_epochs + 1):
        model.train()
        running, seen = 0.0, 0
        for batch in loader:
            mask = batch["leg"].y_mask
            if not mask.any():
                continue
            pred = model(batch)[mask]
            loss = pinball_loss(pred / SCALE_MIN, batch["leg"].y[mask] / SCALE_MIN)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            running += loss.item() * SCALE_MIN * int(mask.sum())
            seen += int(mask.sum())
        val = graph_loss(model, val_graphs) if val_graphs else running / max(seen, 1)
        sched.step(val)
        history.append(
            {
                "epoch": epoch,
                "train_pinball": running / max(seen, 1),
                "val_pinball": val,
                "lr": opt.param_groups[0]["lr"],
                "elapsed_s": time.perf_counter() - started,
            }
        )
        if val < best_val - 1e-4:
            best_val, best_epoch, bad = val, epoch, 0
            best_state = copy.deepcopy(model.state_dict())
        else:
            bad += 1
        if bad >= cfg.patience:
            stopped = "early_stopping"
            break
        if time.perf_counter() - started > cfg.max_minutes * 60:
            stopped = "time_budget"
            break
    model.load_state_dict(best_state)
    model.eval()
    return model, {
        "history": history,
        "best_val_pinball": best_val,
        "best_epoch": best_epoch,
        "epochs_run": len(history),
        "stopped": stopped,
        "seconds": time.perf_counter() - started,
    }


def train_all(ds: Dataset, cfg: TrainConfig, version: str | None = None) -> tuple[ModelBundle, dict]:
    """The bundle (graph model, both baselines, conformal adjustments) and a training report."""
    timings: dict[str, float] = {}
    train, calib = ds.frames["train"], ds.frames["calib"]

    t0 = time.perf_counter()
    propagation = PropagationBaseline().fit(train)
    timings["propagation_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    rng = np.random.default_rng(cfg.seed)
    rows = np.arange(len(train))
    if len(rows) > cfg.hgb_max_rows:
        rows = np.sort(rng.choice(rows, size=cfg.hgb_max_rows, replace=False))
    hgb = HGBBaseline(max_iter=cfg.hgb_max_iter, seed=cfg.seed)
    hgb.fit(ds.encoder.tabular(train.iloc[rows]), train["y"].to_numpy(dtype=float)[rows])
    timings["hgb_s"] = time.perf_counter() - t0

    gnn, gnn_report = train_gnn(ds, cfg)
    timings["gnn_s"] = gnn_report["seconds"]

    bundle = ModelBundle(encoder=ds.encoder, gnn=gnn, propagation=propagation, hgb=hgb, seq_len=ds.seq_len)
    t0 = time.perf_counter()
    if len(calib):
        y = calib["y"].to_numpy(dtype=float)
        horizons = calib["horizon_min"].to_numpy()
        for name in ("gnn", "propagation", "hgb"):
            raw = bundle.predict_raw(name, calib, ds.table)
            bundle.conformal[name] = ConformalAdjuster(0.8).fit(raw, y, horizons)
    timings["calibration_s"] = time.perf_counter() - t0
    bundle.meta = {
        "version": version or f"delay-gnn-{datetime.now(UTC):%Y%m%d%H%M%S}",
        "trained_at": datetime.now(UTC).isoformat(),
        "config": asdict(cfg),
        "data": ds.meta,
        "hgb_rows": int(len(rows)),
        "gnn": {k: v for k, v in gnn_report.items() if k != "history"},
        "timings": timings,
    }
    return bundle, {"timings": timings, "gnn": gnn_report, "hgb_rows": int(len(rows))}
