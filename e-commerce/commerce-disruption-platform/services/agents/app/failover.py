# Author: Animesh Kumar Dubey
"""One language model made of two: the second answers when the first cannot.

Each model has its own route at the AI gateway, with its own key and model name. The switch
happens here and not at the gateway, because Agent Router 1.3 sends a retry to the second
provider with the first provider's key and model name.

Per model there is a circuit breaker (5 failures in a row rest it for 30 seconds), and all model
calls of a process share 8 places. A call never lasts longer than the agent step it belongs to, a
second try included.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

import pybreaker
from pydantic import BaseModel

from app import telemetry
from app.budget import TokenBudget
from app.context import current
from app.providers import AIProviderError, ModelAnswerError, ModelT, OpenAIChatModel

log = logging.getLogger("commerce.agents.failover")
FAILURES_TO_OPEN = 5
OPEN_SECONDS = 30.0
CALLS_AT_ONCE = 8
WAIT_FOR_A_PLACE_SECONDS = 10.0


@dataclass
class ModelRoute:
    name: str  # "primary" or "backup"
    model: OpenAIChatModel
    breaker: pybreaker.CircuitBreaker = field(init=False)
    open_for: float = OPEN_SECONDS

    def __post_init__(self) -> None:
        self.breaker = pybreaker.CircuitBreaker(
            fail_max=FAILURES_TO_OPEN,
            reset_timeout=self.open_for,
            # A readable but wrong answer says nothing about whether the provider is up.
            exclude=[ModelAnswerError],
            name=self.name,
            throw_new_error_on_trip=False,
        )


class FailoverModel:
    def __init__(
        self, routes: Sequence[ModelRoute], budget: TokenBudget, *, at_once: int = CALLS_AT_ONCE
    ) -> None:
        if not routes:
            raise ValueError("At least one model is needed")
        self._routes = list(routes)
        self._budget = budget
        self._places = threading.BoundedSemaphore(at_once)
        for route in self._routes:
            telemetry.watch_breaker(route.name, lambda b=route.breaker: b.current_state == "open")

    @property
    def model_name(self) -> str:
        return " or ".join(route.model.model_name for route in self._routes)

    def generate(self, system_prompt: str, user_prompt: str, response_type: type[ModelT]) -> ModelT:
        self._budget.check()
        if not self._places.acquire(timeout=WAIT_FOR_A_PLACE_SECONDS):
            raise AIProviderError("Too many model calls at once")
        try:
            return self._first_answer(system_prompt, user_prompt, response_type)
        finally:
            self._places.release()

    def _first_answer(self, system: str, user: str, response_type: type[BaseModel]):
        failure: AIProviderError | None = None
        for position, route in enumerate(self._routes):
            context = current()
            left = context.seconds_left() if context else None
            if left is not None and left <= 1:
                raise AIProviderError("The step ran out of time") from failure
            if position:
                telemetry.model_failovers_total.add(1)
                log.warning("Model %s takes over: %s", route.name, failure)
            try:
                answer = route.breaker.call(
                    route.model.generate, system, user, response_type, timeout=left
                )
            except pybreaker.CircuitBreakerError:
                failure = failure or AIProviderError(f"The {route.name} model is resting")
                telemetry.model_calls_total.add(1, {"route": route.name, "result": "resting"})
            except AIProviderError as error:
                failure = error
                telemetry.model_calls_total.add(1, {"route": route.name, "result": "failed"})
            else:
                telemetry.model_calls_total.add(1, {"route": route.name, "result": "answered"})
                return answer
        assert failure is not None
        raise failure
