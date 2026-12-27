"""Settings from environment variables, with defaults that match Docker Compose."""

# Author: Animesh Kumar Dubey
import os
import re
from dataclasses import dataclass, field

_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$", re.I)
_UNIT_S = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def parse_duration(value: str | float | int | None, default: float = 0.0) -> float:
    """Seconds from `30s`, `5m`, `1h`, `250ms` or a bare number of seconds; empty means `default`.

    `0` (in any unit) means "off" to the callers that use it as an interval."""
    if value is None:
        return default
    if isinstance(value, int | float):
        if value < 0:
            raise ValueError(f"a duration cannot be negative: {value}")
        return float(value)
    if not value.strip():
        return default
    found = _DURATION.match(value)
    if found is None:
        raise ValueError(f"not a duration: {value!r} (use 30s, 5m, 1h, 250ms or seconds)")
    return float(found.group(1)) * _UNIT_S[(found.group(2) or "s").lower()]


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    kafka_bootstrap: str = field(default_factory=lambda: _env("KAFKA_BOOTSTRAP", "localhost:9092"))
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://localhost:6379/0"))
    postgres_dsn: str = field(
        default_factory=lambda: _env("POSTGRES_DSN", "postgresql://crewops:crewops@localhost:5432/crewops")
    )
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
    model_check_s: float = field(default_factory=lambda: float(_env("MODEL_CHECK_S", "300")))
