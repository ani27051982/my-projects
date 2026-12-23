# Author: Animesh Kumar Dubey
"""Settings read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class Settings:
    model_path: Path
    kill_switch: bool
    reason_mode: str  # "rules", "hf" or "vllm"
    vllm_url: str
    vllm_model: str
    model_backend: str = "numpy"  # "numpy" or "onnx"
    fx_model_path: Path | None = None
    candidate_model_path: Path | None = None
    rollout_mode: str = "off"
    canary_percent: int = 0
    feature_server_url: str | None = None
    hf_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    otel_endpoint: str | None = None
    redis_url: str | None = None
    oidc_jwks_url: str | None = None
    oidc_issuer: str | None = None
    oidc_audience: str = "route-policy"

    @classmethod
    def from_env(cls) -> Settings:
        model_path = Path(os.getenv("MODEL_PATH", "models/policy.npz"))
        candidate = os.getenv("CANDIDATE_MODEL_PATH")
        return cls(
            model_path=model_path,
            kill_switch=_flag("ROUTING_KILL_SWITCH"),
            reason_mode=os.getenv("REASON_NORMALISER", "rules").lower(),
            vllm_url=os.getenv("VLLM_URL", "http://vllm:8000"),
            vllm_model=os.getenv("VLLM_MODEL", "Qwen/Qwen2.5-7B-Instruct-AWQ"),
            model_backend=os.getenv("MODEL_BACKEND", "numpy").lower(),
            fx_model_path=Path(
                os.getenv("FX_MODEL_PATH", str(model_path.with_name("fx_forecaster.joblib")))
            ),
            candidate_model_path=Path(candidate) if candidate else None,
            rollout_mode=os.getenv("ROLLOUT_MODE", "off").lower(),
            canary_percent=int(os.getenv("CANARY_PERCENT", "0")),
            feature_server_url=os.getenv("FEATURE_SERVER_URL") or None,
            hf_model=os.getenv("HF_REASON_MODEL", "sentence-transformers/all-MiniLM-L6-v2"),
            otel_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
            redis_url=os.getenv("REDIS_URL") or None,
            oidc_jwks_url=os.getenv("OIDC_JWK_SET_URI") or None,
            oidc_issuer=os.getenv("OIDC_ISSUER_URI") or None,
            oidc_audience=os.getenv("OIDC_AUDIENCE", "route-policy"),
        )
