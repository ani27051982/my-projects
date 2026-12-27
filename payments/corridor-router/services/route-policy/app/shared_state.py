# Author: Animesh Kumar Dubey
"""Operator switches shared by every replica through Redis.

A kill switch that only reaches the replica that answered the request is not a kill switch. Every
replica reads the switches at most once a second. When Redis cannot be reached, a replica keeps the
last values it saw; an operator's change is then refused rather than half applied.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

import redis

log = logging.getLogger("route-policy.state")
KEY = "corridor:route-policy:switches"


@dataclass(frozen=True)
class Switches:
    kill_switch: bool = False
    rollout_mode: str = "off"
    canary_percent: int = 0
    promoted: str = ""  # version of the candidate that an operator made the live policy


class SwitchStore(Protocol):
    def read(self) -> Switches: ...
    def update(self, **changes) -> Switches: ...


class LocalSwitches:
    """For one replica without Redis, and for tests."""

    def __init__(self, initial: Switches) -> None:
        self.value = initial

    def read(self) -> Switches:
        return self.value

    def update(self, **changes) -> Switches:
        self.value = replace(self.value, **changes)
        return self.value


class RedisSwitches:
    def __init__(
        self,
        client: redis.Redis,
        initial: Switches,
        max_age: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.initial = initial
        self.last = initial
        self.max_age = max_age
        self.clock = clock
        self.read_at = float("-inf")

    def read(self) -> Switches:
        if self.clock() - self.read_at >= self.max_age:
            self.read_at = self.clock()
            try:
                self.last = self._fetch()
            except redis.RedisError as exc:
                log.warning("Redis unavailable, keeping the last switches: %s", exc)
        return self.last

    def _fetch(self) -> Switches:
        raw = self.client.hgetall(KEY)
        stored = {k.decode(): v.decode() for k, v in raw.items()}
        return Switches(
            kill_switch=stored.get("kill_switch", str(int(self.initial.kill_switch))) == "1",
            rollout_mode=stored.get("rollout_mode", self.initial.rollout_mode),
            canary_percent=int(stored.get("canary_percent", self.initial.canary_percent)),
            promoted=stored.get("promoted", ""),
        )

    def update(self, **changes) -> Switches:
        """Raises redis.RedisError when the change cannot be shared."""
        self.client.hset(
            KEY, mapping={k: int(v) if isinstance(v, bool) else v for k, v in changes.items()}
        )
        self.last = self._fetch()
        self.read_at = self.clock()
        return self.last


def connect(url: str) -> redis.Redis:
    """REDIS_CA_CERT: the authority's file, for a Redis that has its own, such as Memorystore."""
    own_ca = os.getenv("REDIS_CA_CERT")
    trust = {"ssl_ca_certs": own_ca} if own_ca else {}
    return redis.Redis.from_url(url, socket_timeout=0.2, socket_connect_timeout=0.5, **trust)
