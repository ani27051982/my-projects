"""Builds the time-split dataset: leak-free feature rows for every leg and horizon, the airport-hour table, and
graphs per service day. Normalisation statistics come from the training months only."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from torch_geometric.data import HeteroData

from crewops.graph.features import HORIZONS, AirportHourTable, FeatureEncoder
from crewops.graph.snapshot import SnapshotBuilder

SPLITS_2013: dict[str, list[int]] = {"train": [1, 2, 3, 4, 5, 6, 7, 8], "val": [9], "calib": [10], "test": [11, 12]}
SPLIT_NAMES = ("train", "val", "calib", "test")


@dataclass
class Dataset:
    encoder: FeatureEncoder
    table: AirportHourTable
    frames: dict[str, pd.DataFrame]
    seq_len: int = 6
    meta: dict[str, Any] = field(default_factory=dict)
    _graphs: dict[str, list[HeteroData]] = field(default_factory=dict, repr=False)

    def builder(self) -> SnapshotBuilder:
        return SnapshotBuilder(self.encoder, seq_len=self.seq_len)

    def graphs(self, split: str) -> list[HeteroData]:
        if split not in self._graphs:
            self._graphs[split] = self.builder().build_groups(self.frames[split], self.table)
        return self._graphs[split]


def _months(frame: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(frame["service_date"].astype(str)).dt.month


def build_dataset(legs: pd.DataFrame, weather: pd.DataFrame | None, splits: dict[str, list[int]] | None = None,
                  horizons: tuple[int, ...] = HORIZONS, seq_len: int = 6, train_fraction: float = 1.0,
                  seed: int = 0) -> Dataset:
    """Feature rows split by service month; with train_fraction < 1 whole training days are sampled."""
    splits = splits or SPLITS_2013
    missing = [s for s in SPLIT_NAMES if s not in splits]
    if missing:
        raise ValueError(f"splits must name {list(SPLIT_NAMES)}; missing {missing}")
    encoder = FeatureEncoder()
    frame = encoder.leg_features(legs, weather, horizons)
    month = _months(frame)
    frames = {name: frame[month.isin(splits[name])].reset_index(drop=True) for name in SPLIT_NAMES}
    if frames["train"].empty:
        raise ValueError("no training rows in the chosen months")
    train_days_all = sorted(frames["train"]["service_date"].astype(str).unique())
    if train_fraction < 1.0:
        rng = np.random.default_rng(seed)
        keep_n = max(1, int(round(len(train_days_all) * train_fraction)))
        keep = set(rng.choice(train_days_all, size=keep_n, replace=False))
        frames["train"] = frames["train"][frames["train"]["service_date"].astype(str).isin(keep)].reset_index(drop=True)
    table = encoder.airport_hours(legs, weather, float(frame["t_min"].min()) - 60 * (seq_len + 1),
                                  float(frame["t_min"].max()))
    train = frames["train"]
    encoder.fit(train, table.window(float(train["t_min"].min()), float(train["t_min"].max())))
    meta = {
        "splits": {k: list(v) for k, v in splits.items()},
        "rows": {k: int(len(v)) for k, v in frames.items()},
        "legs": {k: int(v["leg_id"].nunique()) for k, v in frames.items()},
        "train_days": int(frames["train"]["service_date"].nunique()),
        "train_days_available": len(train_days_all),
        "train_fraction": train_fraction,
        "horizons": list(horizons),
    }
    return Dataset(encoder, table, frames, seq_len, meta)
