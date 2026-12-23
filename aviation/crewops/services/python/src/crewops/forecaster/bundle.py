"""Everything one model version needs, saved together: encoder statistics, the graph network, both baselines and
the conformal adjustments. A bundle is a plain folder, so MODEL_URI can be a local path or an MLflow artifact."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import torch

from crewops.forecaster.baselines import HGBBaseline, PropagationBaseline
from crewops.forecaster.conformal import ConformalAdjuster
from crewops.forecaster.model import DelayGNN, GNNConfig
from crewops.graph.features import AirportHourTable, FeatureEncoder
from crewops.graph.snapshot import SnapshotBuilder

MODELS = ("gnn", "propagation", "hgb")


@dataclass
class ModelBundle:
    encoder: FeatureEncoder
    gnn: DelayGNN | None = None
    propagation: PropagationBaseline = field(default_factory=PropagationBaseline)
    hgb: HGBBaseline | None = None
    conformal: dict[str, ConformalAdjuster] = field(default_factory=dict)
    seq_len: int = 6
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return str(self.meta.get("version", "unversioned"))

    def builder(self) -> SnapshotBuilder:
        return SnapshotBuilder(self.encoder, seq_len=self.seq_len)

    # ---- prediction -----------------------------------------------------------------------------------------
    @torch.no_grad()
    def predict_gnn(self, frame: pd.DataFrame, table: AirportHourTable, group_key: str = "service_date") -> np.ndarray:
        if self.gnn is None:
            raise RuntimeError("this bundle has no graph model")
        self.gnn.eval()
        frame = frame.reset_index(drop=True)
        out = np.zeros((len(frame), 3))
        builder = self.builder()
        for _, g in frame.groupby(group_key, sort=False):
            out[g.index.to_numpy()] = self.gnn(builder.build(g, table)).numpy()
        return out

    def predict_raw(self, model: str, frame: pd.DataFrame, table: AirportHourTable | None = None) -> np.ndarray:
        if model == "gnn":
            if table is None:
                raise ValueError("the graph model needs the airport-hour table")
            return self.predict_gnn(frame, table)
        if model == "propagation":
            return self.propagation.predict(frame)
        if model == "hgb":
            if self.hgb is None:
                raise RuntimeError("this bundle has no gradient-boosting baseline")
            return self.hgb.predict(self.encoder.tabular(frame))
        raise ValueError(f"unknown model {model}")

    def predict(
        self, model: str, frame: pd.DataFrame, table: AirportHourTable | None = None, calibrated: bool = True
    ) -> np.ndarray:
        pred = self.predict_raw(model, frame, table)
        if calibrated and model in self.conformal:
            pred = self.conformal[model].apply(pred, frame["horizon_min"].to_numpy())
        return pred

    # ---- persistence ----------------------------------------------------------------------------------------
    def save(self, path: str | Path) -> Path:
        out = Path(path)
        out.mkdir(parents=True, exist_ok=True)
        doc = {
            "encoder": self.encoder.to_dict(),
            "gnn_config": self.gnn.cfg.to_dict() if self.gnn is not None else None,
            "propagation": self.propagation.to_dict(),
            "conformal": {k: v.to_dict() for k, v in self.conformal.items()},
            "seq_len": self.seq_len,
            "meta": self.meta,
        }
        (out / "bundle.json").write_text(json.dumps(doc, indent=2, default=str))
        if self.gnn is not None:
            torch.save(self.gnn.state_dict(), out / "gnn.pt")
        if self.hgb is not None:
            joblib.dump(self.hgb, out / "hgb.joblib")
        return out

    @classmethod
    def load(cls, path: str | Path) -> ModelBundle:
        src = Path(path)
        doc = json.loads((src / "bundle.json").read_text())
        gnn = None
        if doc.get("gnn_config"):
            gnn = DelayGNN(GNNConfig(**doc["gnn_config"]))
            gnn.load_state_dict(torch.load(src / "gnn.pt", map_location="cpu", weights_only=True))
            gnn.eval()
        hgb = joblib.load(src / "hgb.joblib") if (src / "hgb.joblib").exists() else None
        return cls(
            encoder=FeatureEncoder.from_dict(doc["encoder"]),
            gnn=gnn,
            propagation=PropagationBaseline.from_dict(doc["propagation"]),
            hgb=hgb,
            conformal={k: ConformalAdjuster.from_dict(v) for k, v in doc.get("conformal", {}).items()},
            seq_len=int(doc.get("seq_len", 6)),
            meta=doc.get("meta", {}),
        )


def resolve_uri(uri: str) -> Path:
    """A local folder, a file: URI, or an MLflow runs:/ or models:/ URI downloaded to a local folder."""
    if uri.startswith(("runs:/", "models:/", "mlflow-artifacts:/")):
        os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
        import mlflow

        return Path(mlflow.artifacts.download_artifacts(artifact_uri=uri))
    if uri.startswith("file://"):
        return Path(uri[len("file://") :])
    return Path(uri)


def load_bundle(uri: str) -> ModelBundle:
    return ModelBundle.load(resolve_uri(uri))
