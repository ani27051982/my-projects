"""A tiny synthetic dataset and a bundle trained on it in a few seconds."""

# Author: Animesh Kumar Dubey
import pytest

from crewops.ml.dataset import build_dataset
from crewops.ml.synthetic import synthetic_network
from crewops.ml.train import TrainConfig, train_all

SPLITS = {"train": [1], "val": [2], "calib": [3], "test": [4]}
TINY = TrainConfig(hidden=16, heads=2, max_epochs=2, batch_days=2, threads=2, hgb_max_iter=20)


@pytest.fixture(scope="session")
def tiny_data():
    return synthetic_network(days=8, tails=8, day_step=15, seed=3)


@pytest.fixture(scope="session")
def tiny_ds(tiny_data):
    legs, weather = tiny_data
    return build_dataset(legs, weather, SPLITS)


@pytest.fixture(scope="session")
def tiny_bundle(tiny_ds):
    bundle, _ = train_all(tiny_ds, TINY, version="delay-gnn-test")
    return bundle


@pytest.fixture(scope="session")
def bundle_dir(tiny_bundle, tmp_path_factory):
    return tiny_bundle.save(tmp_path_factory.mktemp("bundle") / "delay-gnn")


@pytest.fixture(scope="session")
def tiny_cfg():
    return TINY


@pytest.fixture(scope="session")
def splits():
    return SPLITS
