"""Settings from environment variables. Author: Animesh Kumar Dubey."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def _bundled(name: str) -> Path:
    """Where a file that ships with the service is: in the wheel, or in the source tree."""
    packaged = PACKAGE / "bundled" / name
    return packaged if packaged.exists() else PACKAGE.parents[1] / name


@dataclass(frozen=True)
class Settings:
    consumer_enabled: bool = False
    kafka_bootstrap: str = "localhost:9092"
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_database: str = "exam_platform"
    retention_days: int = 30
    model_path: Path = _bundled("models") / "risk_model.json"
    policy_dir: Path = _bundled("policies")
    qdrant_url: str | None = None
    embedding_model: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        defaults = cls()
        retention_days = int(env.get("SIGNAL_RETENTION_DAYS", defaults.retention_days))
        if retention_days < 1:
            raise ValueError("SIGNAL_RETENTION_DAYS must be at least 1")
        return cls(
            consumer_enabled=env.get("ENABLE_KAFKA_CONSUMER", "false").lower() == "true",
            kafka_bootstrap=env.get("KAFKA_BOOTSTRAP_SERVERS", defaults.kafka_bootstrap),
            mongodb_uri=env.get("MONGODB_URI", defaults.mongodb_uri),
            mongodb_database=env.get("MONGODB_DATABASE", defaults.mongodb_database),
            retention_days=retention_days,
            model_path=Path(env.get("MODEL_PATH", defaults.model_path)),
            policy_dir=Path(env.get("POLICY_DIR", defaults.policy_dir)),
            qdrant_url=env.get("QDRANT_URL") or None,
            embedding_model=env.get("EMBEDDING_MODEL") or None,
        )
