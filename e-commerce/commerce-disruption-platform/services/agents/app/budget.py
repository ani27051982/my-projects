# Author: Animesh Kumar Dubey
"""How many model tokens a tenant may use per hour, counted in Redis for all workers together.

The count is checked before a model call and raised after it, so the last call of an hour may go a
little over. When Redis is away the calls go on uncounted: a budget is a cost limit, not a safety
check, and the number of calls per investigation is still limited.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Any

import redis

from app.context import current
from app.providers import AIProviderError

log = logging.getLogger("commerce.agents.budget")
DEFAULT_TOKENS_PER_HOUR = 200_000


class TokenBudgetExceededError(AIProviderError):
    """This tenant's model tokens for the hour are used up."""


class TokenBudget:
    def __init__(
        self, store: Any, per_hour: int, *, clock: Callable[[], float] = time.time
    ) -> None:
        self._store = store
        self._per_hour = per_hour
        self._clock = clock

    @classmethod
    def from_environment(cls) -> TokenBudget:
        store = redis.Redis.from_url(
            os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            socket_timeout=1,
            socket_connect_timeout=1,
        )
        per_hour = os.getenv("TOKENS_PER_TENANT_HOUR", "").strip() or DEFAULT_TOKENS_PER_HOUR
        return cls(store, int(per_hour))

    def _key(self) -> str | None:
        context = current()
        return f"tokens:{context.tenant_id}:{int(self._clock() // 3600)}" if context else None

    def check(self) -> None:
        """Raise when the tenant of the current call has nothing left this hour."""
        key = self._key()
        if key is None:
            return
        try:
            used = int(self._store.get(key) or 0)
        except redis.RedisError as error:
            log.warning("Token budget not checked: %s", type(error).__name__)
            return
        if used >= self._per_hour:
            raise TokenBudgetExceededError("The tenant's model budget for this hour is used up")

    def spend(self, tokens: int) -> None:
        key = self._key()
        if key is None or tokens <= 0:
            return
        try:
            pipeline = self._store.pipeline()
            pipeline.incrby(key, tokens)
            pipeline.expire(key, 7_200)
            pipeline.execute()
        except redis.RedisError as error:
            log.warning("%d tokens not counted: %s", tokens, type(error).__name__)
