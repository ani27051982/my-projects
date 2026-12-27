# Author: Animesh Kumar Dubey
"""Every setting that Docker Compose or the Helm chart gives a Python service is read somewhere. A setting nobody reads
looks like a switch and does nothing."""

from __future__ import annotations

import re
from dataclasses import fields

import yaml

from crewops.common.config import Settings
from crewops.common.paths import project_root

ROOT = project_root()
SRC = ROOT / "services" / "python" / "src" / "crewops"
# Read by libraries (boto3, MLflow, OpenTelemetry) or by the image's health check, not by our own code.
BY_LIBRARIES = re.compile(r"^(AWS_|MLFLOW_|OTEL_)")
OTHER_LANGUAGES = re.compile(r"^(SPRING_|DB_|REDIS_HOST|REDIS_PORT|OIDC_AUTHORITY|MLFLOW_URL)")


def _read_by_the_code() -> set[str]:
    text = "\n".join(p.read_text() for p in SRC.rglob("*.py"))
    dags = "\n".join(p.read_text() for p in (ROOT / "orchestration" / "dags").glob("*.py"))
    return set(re.findall(r"[\"'{]([A-Z][A-Z0-9_]{2,})\b", text + dags))


def _unread(names: set[str]) -> list[str]:
    known = _read_by_the_code()
    return sorted(n for n in names if n not in known and not BY_LIBRARIES.match(n) and not OTHER_LANGUAGES.match(n))


def test_every_field_of_settings_is_used():
    text = "\n".join(p.read_text() for p in SRC.rglob("*.py") if p.name != "config.py")
    assert [f.name for f in fields(Settings) if not re.search(rf"\.{f.name}\b", text)] == []


def test_compose_settings():
    services = yaml.safe_load((ROOT / "deploy" / "compose" / "docker-compose.yml").read_text())["services"]
    ours = [s for s in services.values() if "crewops-python" in s.get("image", "") or "airflow" in s.get("image", "")]
    names = {n for s in ours for n in s["environment"] if not n.startswith("AIRFLOW__")}
    # replay-day's own small script reads these.
    assert _unread(names - {"CREWOPS_DEV_PASSWORD", "REPLAY_DAY", "REPLAY_SPEED", "STORM_HUB"}) == []


def test_helm_settings():
    chart = ROOT / "deploy" / "helm" / "crewops"
    services = yaml.safe_load((chart / "values.yaml").read_text())["services"].values()
    names = {n for s in services if s["kind"] == "python" for n in s.get("env", {})}
    names |= set(re.findall(r"^  ([A-Z][A-Z0-9_]+):", (chart / "templates" / "config.yaml").read_text(), re.M))
    assert _unread(names) == []
