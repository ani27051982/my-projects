"""Builds the heterogeneous graph the delay model reads, and the network.snapshot.v1 event that announces it.

Node types: `leg` (one node per leg and horizon, features known at T = sched_dep - h) and `airport_hour`
(airport state at the top of the hour containing T, with the previous hours as a GRU sequence).
Edge types, all pointing forward in time so no node receives a feature computed after its own T:
- (leg, rotation, leg): the same tail's previous leg to this leg, edge_attr = turn gap in hours;
- (leg, peer, leg): legs from the same origin scheduled up to 30 minutes earlier (or at the same minute),
  edge_attr = minutes earlier / 30;
- (airport_hour, informs, leg): the origin's hour node to the leg, edge_attr = minutes from the hour to T / 60.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch
from torch_geometric.data import HeteroData

from crewops.common import lake
from crewops.graph.features import PEER_WINDOW_MIN, AirportHourTable, FeatureEncoder

ROTATION = ("leg", "rotation", "leg")
PEER = ("leg", "peer", "leg")
INFORMS = ("airport_hour", "informs", "leg")
EDGE_TYPES = (ROTATION, PEER, INFORMS)


class SnapshotBuilder:
    def __init__(
        self, encoder: FeatureEncoder, seq_len: int = 6, peer_window: float = PEER_WINDOW_MIN, max_peers: int = 8
    ) -> None:
        self.encoder = encoder
        self.seq_len = seq_len
        self.peer_window = peer_window
        self.max_peers = max_peers

    def build(self, frame: pd.DataFrame, table: AirportHourTable) -> HeteroData:
        frame = frame.reset_index(drop=True)
        n = len(frame)
        data = HeteroData()
        x = self.encoder.matrix(frame) if n else np.zeros((0, len(self.encoder.feature_names())), np.float32)
        data["leg"].x = torch.tensor(x, dtype=torch.float32)
        y = frame["y"].to_numpy(dtype=np.float32) if n else np.zeros(0, np.float32)
        data["leg"].y = torch.tensor(np.nan_to_num(y, nan=0.0), dtype=torch.float32)
        data["leg"].y_mask = torch.tensor(np.isfinite(y), dtype=torch.bool)
        horizon = frame["horizon_min"].to_numpy(dtype=np.int64) if n else np.zeros(0, np.int64)
        data["leg"].horizon = torch.tensor(horizon, dtype=torch.long)
        data["leg"].row = torch.arange(n)

        # airport-hour nodes: the hour containing T
        t = frame["t_min"].to_numpy(dtype=float) if n else np.zeros(0)
        hour = np.floor(t / 60) * 60
        flat = table.flat_index(frame["origin"].to_numpy(dtype=object) if n else np.zeros(0, object), hour)
        valid = flat >= 0
        uniq, inverse = np.unique(flat[valid], return_inverse=True)
        seq = self.encoder.airport_matrix(table.sequences(uniq, self.seq_len))
        data["airport_hour"].x_seq = torch.tensor(seq, dtype=torch.float32)
        last = seq[:, -1, :] if len(uniq) else np.zeros((0, table.values.shape[-1]), np.float32)
        data["airport_hour"].x = torch.tensor(last, dtype=torch.float32)
        data["airport_hour"].num_nodes = len(uniq)
        leg_rows = np.flatnonzero(valid)
        data[INFORMS].edge_index = _edges(inverse, leg_rows)
        data[INFORMS].edge_attr = _attr((t[leg_rows] - hour[leg_rows]) / 60.0)

        src, dst, gap = self._rotation(frame)
        data[ROTATION].edge_index = _edges(src, dst)
        data[ROTATION].edge_attr = _attr(gap / 60.0)

        src, dst, lead = self._peers(frame)
        data[PEER].edge_index = _edges(src, dst)
        data[PEER].edge_attr = _attr(lead / self.peer_window)
        return data

    def build_groups(self, frame: pd.DataFrame, table: AirportHourTable, key: str = "service_date") -> list[HeteroData]:
        """One graph per group (by default per service day), the unit of a training mini-batch."""
        return [self.build(g, table) for _, g in frame.groupby(key, sort=True)]

    @staticmethod
    def _rotation(frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if len(frame) == 0:
            return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
        nodes = pd.DataFrame(
            {
                "leg_id": frame["leg_id"].to_numpy(),
                "horizon_min": frame["horizon_min"].to_numpy(),
                "src": np.arange(len(frame)),
            }
        )
        want = pd.DataFrame(
            {
                "leg_id": frame["prev_leg_id"].to_numpy(),
                "horizon_min": frame["horizon_min"].to_numpy(),
                "dst": np.arange(len(frame)),
                "gap": frame["turn_gap_min"].to_numpy(dtype=float),
            }
        )
        want = want[want["leg_id"].notna()]
        hit = want.merge(nodes, on=["leg_id", "horizon_min"], how="inner")
        return hit["src"].to_numpy(np.int64), hit["dst"].to_numpy(np.int64), hit["gap"].to_numpy(float)

    def _peers(self, frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        srcs, dsts, leads = [], [], []
        if len(frame):
            keyed = frame[["origin", "horizon_min", "sched_dep_min"]].reset_index(drop=True)
            for _, g in keyed.groupby(["origin", "horizon_min"], sort=False):
                order = np.argsort(g["sched_dep_min"].to_numpy(), kind="stable")
                rows = g.index.to_numpy()[order]
                s = g["sched_dep_min"].to_numpy()[order]
                hi = np.searchsorted(s, s, side="right")
                lo = np.maximum(np.searchsorted(s, s - self.peer_window, side="left"), hi - self.max_peers - 1)
                counts = hi - lo
                dst_pos = np.repeat(np.arange(len(s)), counts)
                starts = np.repeat(np.cumsum(counts) - counts, counts)
                src_pos = np.repeat(lo, counts) + (np.arange(int(counts.sum())) - starts)
                keep = src_pos != dst_pos
                src_pos, dst_pos = src_pos[keep], dst_pos[keep]
                srcs.append(rows[src_pos])
                dsts.append(rows[dst_pos])
                leads.append(s[dst_pos] - s[src_pos])
        if not srcs:
            return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
        return np.concatenate(srcs), np.concatenate(dsts), np.concatenate(leads)


def _edges(src: np.ndarray, dst: np.ndarray) -> torch.Tensor:
    return torch.tensor(
        np.stack([np.asarray(src, np.int64), np.asarray(dst, np.int64)]).reshape(2, -1), dtype=torch.long
    )


def _attr(values: np.ndarray) -> torch.Tensor:
    return torch.tensor(np.asarray(values, dtype=np.float32).reshape(-1, 1), dtype=torch.float32)


def snapshot_payload(run_id: str, as_of: datetime | str, lake_path: str, legs: int) -> dict[str, Any]:
    """A network.snapshot.v1 event body (event_id and occurred_at included)."""
    stamp = pd.Timestamp(as_of)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return {
        "event_id": str(uuid.uuid4()),
        "occurred_at": datetime.now(UTC).isoformat(),
        "run_id": run_id,
        "as_of": stamp.isoformat(),
        "lake_path": lake_path,
        "legs": int(legs),
    }


def write_snapshot(
    graph: HeteroData, frame: pd.DataFrame, lake_dir: str | Path, run_id: str, as_of: datetime | str
) -> dict[str, Any]:
    """Write the features as Parquet and the graph as a PyTorch file, then return the event that announces them.
    `lake_dir` is a local folder or an object storage address (crewops.common.lake).

    The event is built only after both files are fully written, so a consumer never sees half a snapshot.
    """
    out = lake.join(lake_dir, "snapshots", run_id)
    legs, saved = io.BytesIO(), io.BytesIO()
    frame.astype({"service_date": str}).to_parquet(legs, index=False)
    torch.save(graph, saved)
    lake.write(f"{out}/legs.parquet", legs.getvalue())
    lake.write(f"{out}/graph.pt", saved.getvalue())
    return snapshot_payload(run_id, as_of, out, int(frame["leg_id"].nunique()) if len(frame) else 0)
