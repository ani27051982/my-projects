# Author: Animesh Kumar Dubey
"""Settings read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    model_path: Path
    kill_switch: bool
    reason_mode: str  # "rules" or "vllm"
    vllm_url: str
    vllm_model: str

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            model_path=Path(os.getenv("MODEL_PATH", "models/policy.npz")),
            kill_switch=os.getenv("ROUTING_KILL_SWITCH", "false").lower() in {"1", "true", "yes"},
            reason_mode=os.getenv("REASON_NORMALISER", "rules").lower(),
            vllm_url=os.getenv("VLLM_URL", "http://vllm:8000"),
            vllm_model=os.getenv("VLLM_MODEL", "Qwen/Qwen2.5-7B-Instruct-AWQ"),
        )
