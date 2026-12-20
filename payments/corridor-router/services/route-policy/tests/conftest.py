# Author: Animesh Kumar Dubey
import os

# MLflow must not send usage data from tests.
os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
os.environ.setdefault("DO_NOT_TRACK", "true")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
from pathlib import Path

import pytest

from app.features import Context, Route
from app.policy import NeuralLinearPolicy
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
