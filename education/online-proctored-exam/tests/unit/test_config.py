# Author: Animesh Kumar Dubey
import ssl
from pathlib import Path

import pytest

from ai_risk import config
from ai_risk.config import Settings

pytestmark = pytest.mark.unit


def test_defaults_point_at_the_files_that_ship_with_the_service():
    settings = Settings.from_env({})
    assert settings.model_path.is_file()
    assert (settings.policy_dir / "appeals.md").is_file()
    assert settings.consumer_enabled is False
    assert settings.retention_days == 30
    assert settings.qdrant_url is None


def test_everything_can_be_set_from_the_environment():
    settings = Settings.from_env(
        {
            "ENABLE_KAFKA_CONSUMER": "TRUE",
            "KAFKA_BOOTSTRAP_SERVERS": "kafka:9092",
            "MONGODB_URI": "mongodb://mongo",
            "MONGODB_DATABASE": "exams",
            "SIGNAL_RETENTION_DAYS": "7",
            "MODEL_PATH": "/m.json",
            "POLICY_DIR": "/p",
            "QDRANT_URL": "http://qdrant:6333",
            "EMBEDDING_MODEL": "mini",
        }
    )
    assert settings == Settings(
        True,
        "kafka:9092",
        "mongodb://mongo",
        "exams",
        7,
        Path("/m.json"),
        Path("/p"),
        "http://qdrant:6333",
        "mini",
    )


def test_kafka_is_open_locally_and_has_tls_and_a_login_elsewhere():
    assert Settings().kafka_connection() == {
        "bootstrap_servers": "localhost:9092",
        "security_protocol": "PLAINTEXT",
    }
    settings = Settings.from_env(
        {
            "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
            "KAFKA_SASL_USERNAME": "exam-ai",
            "KAFKA_SASL_PASSWORD": "not-in-the-log",
        }
    )
    connection = settings.kafka_connection()
    assert connection["ssl_context"].verify_mode == ssl.CERT_REQUIRED
    assert connection["sasl_mechanism"] == "SCRAM-SHA-512"
    assert connection["sasl_plain_username"] == "exam-ai"
    assert connection["sasl_plain_password"] == "not-in-the-log"
    assert "not-in-the-log" not in repr(settings)


def test_signals_cannot_be_kept_for_no_time_at_all():
    with pytest.raises(ValueError, match="SIGNAL_RETENTION_DAYS"):
        Settings.from_env({"SIGNAL_RETENTION_DAYS": "0"})


def test_an_installed_wheel_uses_its_own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PACKAGE", tmp_path / "ai_risk")
    (tmp_path / "ai_risk/bundled/policies").mkdir(parents=True)
    assert config._bundled("policies") == tmp_path / "ai_risk/bundled/policies"
