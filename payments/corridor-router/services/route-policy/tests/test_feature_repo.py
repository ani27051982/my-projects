# Author: Animesh Kumar Dubey
"""The feature store definitions, applied by the real Feast on a real Redis."""

import runpy
import shutil
from pathlib import Path

import pyarrow.parquet as pq
from fastapi.testclient import TestClient
from feast import FeatureStore
from feast.feature_server import get_app

from app.health import RouteHealth
from app.online_features import FeatureServerClient

REPO = Path(__file__).parents[1] / "feature_repo"


def test_health_makes_the_round_trip_through_feast(redis_url, store, tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    shutil.copytree(REPO, repo, ignore=shutil.ignore_patterns("data", "__pycache__"))
    monkeypatch.chdir(repo)
    monkeypatch.setenv("REDIS_CONNECTION_STRING", redis_url.removeprefix("redis://"))
    runpy.run_path(str(REPO / "bootstrap.py"), run_name="__main__")
    history = Path(capsys.readouterr().out.strip())
    assert pq.read_table(history).num_rows == 0
    before = history.stat().st_mtime_ns
    runpy.run_path(str(REPO / "bootstrap.py"), run_name="__main__")
    assert history.stat().st_mtime_ns == before, "an existing history is never replaced"

    definitions = runpy.run_path(str(REPO / "definitions.py"))
    feast = FeatureStore(repo_path=str(repo))
    feast.apply(
        [definitions["route"], definitions["route_health_push"], definitions["route_health"]]
    )

    # Our client against Feast's own HTTP server: the two must agree on every field.
    with TestClient(get_app(feast)) as server:
        client = FeatureServerClient("http://testserver", server)
        saved = RouteHealth("atlas-swift", 41, 0.25, 0.0, 5.5, "down", updated_at=1766400000.5)
        client.push(saved)
        assert client.route_health(["atlas-swift", "never-seen"]) == {"atlas-swift": saved}
    assert "data" in {p.name for p in repo.iterdir()}
