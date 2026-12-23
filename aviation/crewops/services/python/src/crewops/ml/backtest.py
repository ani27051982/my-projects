"""Backtest: scores every model on months it never saw, after the calibration month's conformal adjustment
(and before it, for reference)."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import UTC, datetime

from crewops.forecaster.bundle import MODELS, ModelBundle
from crewops.ml.dataset import Dataset
from crewops.ml.metrics import paired_bootstrap, pinball_rows, report


def backtest(bundle: ModelBundle, ds: Dataset, splits: tuple[str, ...] = ("test",), candidate: str = "gnn") -> dict:
    """Results for the first split under "models" (the gate reads these) and for every split under "splits".

    "comparisons" holds, for the first split, the candidate's calibrated pinball loss minus each other model's,
    with a 95% interval from a day-level paired bootstrap, so a narrow win can be told apart from noise.
    """
    by_split: dict[str, dict] = {}
    comparisons: dict[str, dict] = {}
    for split in splits:
        frame = ds.frames[split]
        y = frame["y"].to_numpy(dtype=float)
        horizons = frame["horizon_min"].to_numpy()
        models = {}
        calibrated = {}
        for name in MODELS:
            if (name == "gnn" and bundle.gnn is None) or (name == "hgb" and bundle.hgb is None):
                continue
            raw = bundle.predict_raw(name, frame, ds.table)
            cal = bundle.conformal[name].apply(raw, horizons) if name in bundle.conformal else raw
            models[name] = {"calibrated": report(cal, y, horizons), "raw": report(raw, y, horizons)}
            calibrated[name] = cal
        if split == splits[0] and candidate in calibrated:
            days = frame["service_date"].astype(str).to_numpy()
            mine = pinball_rows(calibrated[candidate], y)
            for name, pred in calibrated.items():
                if name != candidate:
                    comparisons[f"{candidate}-{name}"] = paired_bootstrap(mine, pinball_rows(pred, y), days)
        by_split[split] = {"months": ds.meta.get("splits", {}).get(split), "rows": int(len(frame)), "models": models}
    first = by_split[splits[0]]
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "model_version": bundle.version,
        "split": splits[0],
        "months": first["months"],
        "models": first["models"],
        "winners": winners(first["models"]),
        "comparisons": comparisons,
        "splits": by_split,
    }


def winners(models: dict) -> dict[str, str]:
    """The model with the lowest calibrated pinball loss, overall and per horizon."""
    if not models:
        return {}
    out = {"overall": min(models, key=lambda m: models[m]["calibrated"]["overall"]["pinball"])}
    any_model = next(iter(models.values()))
    for h in any_model["calibrated"]["by_horizon"]:
        out[h] = min(models, key=lambda m: models[m]["calibrated"]["by_horizon"][h]["pinball"])
    return out
