"""Settings from environment variables. Author: Animesh Kumar Dubey."""

import os
import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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
    kafka_protocol: str = "PLAINTEXT"
    kafka_mechanism: str = "SCRAM-SHA-512"
    kafka_username: str | None = None
    kafka_password: str | None = field(default=None, repr=False)
    kafka_ca_file: str | None = None

    def kafka_connection(self) -> dict[str, Any]:
        """How to reach Kafka: open on your own computer, with TLS and a login anywhere else."""
        options: dict[str, Any] = {
            "bootstrap_servers": self.kafka_bootstrap,
            "security_protocol": self.kafka_protocol,
        }
        if self.kafka_protocol.endswith("SSL"):
            options["ssl_context"] = ssl.create_default_context(cafile=self.kafka_ca_file)
        if self.kafka_protocol.startswith("SASL"):
            options |= {
                "sasl_mechanism": self.kafka_mechanism,
                "sasl_plain_username": self.kafka_username,
                "sasl_plain_password": self.kafka_password,
            }
        return options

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
            kafka_protocol=env.get("KAFKA_SECURITY_PROTOCOL", defaults.kafka_protocol),
            kafka_mechanism=env.get("KAFKA_SASL_MECHANISM", defaults.kafka_mechanism),
            kafka_username=env.get("KAFKA_SASL_USERNAME") or None,
            kafka_password=env.get("KAFKA_SASL_PASSWORD") or None,
            kafka_ca_file=env.get("KAFKA_CA_FILE") or None,
        )
