"""Settings from environment variables, with defaults that match Docker Compose."""
# Author: Animesh Kumar Dubey
import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    kafka_bootstrap: str = field(default_factory=lambda: _env("KAFKA_BOOTSTRAP", "localhost:9092"))
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://localhost:6379/0"))
    postgres_dsn: str = field(default_factory=lambda: _env("POSTGRES_DSN", "postgresql://crewops:crewops@localhost:5432/crewops"))
    mongo_url: str = field(default_factory=lambda: _env("MONGO_URL", "mongodb://localhost:27017/crewops"))
    lake_uri: str = field(default_factory=lambda: _env("LAKE_URI", "/tmp/crewops-lake"))
    model_uri: str = field(default_factory=lambda: _env("MODEL_URI", ""))
    shadow_model_uri: str = field(default_factory=lambda: _env("SHADOW_MODEL_URI", ""))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", ""))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "stand-in"))
    prompt_version: str = field(default_factory=lambda: _env("PROMPT_VERSION", "notam-v1"))
    risk_threshold: float = field(default_factory=lambda: float(_env("RISK_THRESHOLD", "0.3")))
    paths: int = field(default_factory=lambda: int(_env("PATHS", "2000")))
    solve_deadline_s: int = field(default_factory=lambda: int(_env("SOLVE_DEADLINE", "60")))
    confidence_min: float = field(default_factory=lambda: float(_env("CONFIDENCE_MIN", "0.8")))
    # Resilience: LLM calls, circuit breakers and the model registry
    llm_timeout_s: float = field(default_factory=lambda: float(_env("LLM_TIMEOUT_S", "20")))
    llm_retries: int = field(default_factory=lambda: int(_env("LLM_RETRIES", "2")))
    llm_max_concurrency: int = field(default_factory=lambda: int(_env("LLM_MAX_CONCURRENCY", "16")))
    breaker_failures: int = field(default_factory=lambda: int(_env("BREAKER_FAILURES", "5")))
    breaker_reset_s: float = field(default_factory=lambda: float(_env("BREAKER_RESET_S", "30")))
    model_load_timeout_s: float = field(default_factory=lambda: float(_env("MODEL_LOAD_TIMEOUT_S", "120")))
