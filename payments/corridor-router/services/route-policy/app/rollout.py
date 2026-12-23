# Author: Animesh Kumar Dubey
"""Shadow and canary rollout of a candidate policy next to the live one.

- off: only the live (champion) policy decides.
- shadow: the candidate also decides on every request, but its choice is only
  recorded; agreement with the champion is counted.
- canary: a fixed share of payouts, picked by a hash of the payout id, is
  routed by the candidate. Every attempt of one payout uses the same policy,
  and the stored propensities are those of the policy that decided.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field

MODES = ("off", "shadow", "canary")


def bucket(request_id: str) -> int:
    """0-99, stable per payout: the attempt suffix after '#' is ignored."""
    payout = request_id.split("#", 1)[0]
    return int.from_bytes(hashlib.sha256(payout.encode()).digest()[:4], "big") % 100


@dataclass
class RolloutStats:
    shadow_decisions: int = 0
    shadow_agreements: int = 0
    canary_decisions: int = 0
    champion_decisions: int = 0

    def as_dict(self) -> dict:
        rate = self.shadow_agreements / self.shadow_decisions if self.shadow_decisions else None
        return {**self.__dict__, "shadow_agreement_rate": rate}


@dataclass
class Rollout:
    mode: str = "off"
    canary_percent: int = 0
    stats: RolloutStats = field(default_factory=RolloutStats)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def configure(self, mode: str, canary_percent: int = 0) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if not 0 <= canary_percent <= 100:
            raise ValueError("canary_percent must be between 0 and 100")
        with self._lock:
            percent = canary_percent if mode == "canary" else 0
            if (mode, percent) == (self.mode, self.canary_percent):
                return  # nothing new: keep the counts
            self.mode = mode
            self.canary_percent = percent
            self.stats = RolloutStats()

    def use_candidate(self, request_id: str) -> bool:
        return self.mode == "canary" and bucket(request_id) < self.canary_percent

    def record(self, *, canary: bool, shadow_agreed: bool | None) -> None:
        with self._lock:
            if canary:
                self.stats.canary_decisions += 1
            else:
                self.stats.champion_decisions += 1
            if shadow_agreed is not None:
                self.stats.shadow_decisions += 1
                self.stats.shadow_agreements += int(shadow_agreed)

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "canary_percent": self.canary_percent,
            "stats": self.stats.as_dict(),
        }
