"""Resilience patterns for calls that leave the process: circuit breaker, bulkhead, retry with back-off and
full jitter, timeout and a token-bucket rate limiter. No third-party dependencies; every piece is
thread-safe and works as a wrapper (`breaker.call(fn, ...)`) or a decorator (`@breaker`), on plain
functions and on coroutines alike.

Recommended order when several are combined (what `Policy` does): retry, then circuit breaker, then
bulkhead, then timeout, then the call. A retry therefore stops at once when the breaker opens, and
every attempt is counted by the breaker.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import asyncio
import enum
import functools
import inspect
import logging
import math
import random
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, TypeVar

from crewops.common.telemetry import Metrics

log = logging.getLogger(__name__)
T = TypeVar("T")
ExcTypes = tuple[type[BaseException], ...]


# Errors -------------------------------------------------------------------------------------------------------
class ResilienceError(RuntimeError):
    """A call was refused or cut short by a resilience guard, not by the remote side."""


class CircuitOpenError(ResilienceError):
    def __init__(self, name: str, retry_in: float) -> None:
        super().__init__(f"circuit {name} is open; next trial in {max(retry_in, 0.0):.1f}s")
        self.name = name
        self.retry_in = retry_in


class BulkheadFullError(ResilienceError):
    def __init__(self, name: str, limit: int) -> None:
        super().__init__(f"bulkhead {name} is full ({limit} calls in flight)")
        self.name = name
        self.limit = limit


class RateLimitedError(ResilienceError):
    def __init__(self, name: str) -> None:
        super().__init__(f"rate limiter {name} has no permit left")
        self.name = name


class CallTimeoutError(ResilienceError, TimeoutError):
    def __init__(self, name: str, seconds: float) -> None:
        super().__init__(f"call {name} took longer than {seconds:g}s")
        self.name = name
        self.seconds = seconds


class RetryableError(Exception):
    """Raise (or subclass) this to mark a failure as worth another attempt."""


def _is_async(fn: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(fn)


def _decorate(guard: Any, fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap fn so that each call goes through guard.call (sync) or guard.acall (async)."""
    if _is_async(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            return await guard.acall(fn, *args, **kwargs)

        return async_wrapper

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return guard.call(fn, *args, **kwargs)

    return wrapper


# Circuit breaker ----------------------------------------------------------------------------------------------
class BreakerState(enum.IntEnum):
    CLOSED = 0
    OPEN = 1
    HALF_OPEN = 2


class CircuitBreaker:
    """Closed -> open after `failure_threshold` failures in a row, or when the failure rate over the last
    `window` calls reaches `failure_rate` (once at least `min_calls` were seen). Open rejects at once with
    CircuitOpenError. After `reset_timeout` seconds it turns half-open and lets `half_open_max_calls` trial
    calls through at the same time: `success_threshold` successes close it again, one failure re-opens it.

    Only exceptions in `failure_on` (and not in `ignore`) count as failures; any other exception passes
    through and counts as a success for the state machine, because the remote side did answer.
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        failure_rate: float = 0.5,
        window: int = 20,
        min_calls: int = 10,
        reset_timeout: float = 30.0,
        half_open_max_calls: int = 1,
        success_threshold: int = 1,
        failure_on: ExcTypes = (Exception,),
        ignore: ExcTypes = (),
        metrics: Metrics | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1 or window < 1 or half_open_max_calls < 1 or success_threshold < 1:
            raise ValueError("thresholds, window and trial calls must be at least 1")
        if not 0.0 < failure_rate <= 1.0:
            raise ValueError("failure_rate must be in (0, 1]")
        self.name = name
        self.failure_threshold = failure_threshold
        self.failure_rate = failure_rate
        self.window = window
        self.min_calls = min_calls
        self.reset_timeout = reset_timeout
        self.half_open_max_calls = half_open_max_calls
        self.success_threshold = success_threshold
        self.failure_on = failure_on
        self.ignore = ignore
        self.metrics = metrics
        self.clock = clock
        self._lock = threading.RLock()
        self._state = BreakerState.CLOSED
        self._outcomes: deque[bool] = deque(maxlen=window)  # True = failure
        self._consecutive = 0
        self._opened_at = 0.0
        self._trials = 0
        self._trial_successes = 0
        self.rejected = 0
        self.last_error: str | None = None
        self.opened_count = 0
        self._publish_state()

    # state ------------------------------------------------------------------------------------------------
    @property
    def state(self) -> BreakerState:
        with self._lock:
            self._maybe_half_open()
            return self._state

    def _maybe_half_open(self) -> None:
        if self._state is BreakerState.OPEN and self.clock() - self._opened_at >= self.reset_timeout:
            self._transition(BreakerState.HALF_OPEN)

    def _transition(self, new: BreakerState) -> None:
        if new is self._state:
            return
        old, self._state = self._state, new
        if new is BreakerState.OPEN:
            self._opened_at = self.clock()
            self.opened_count += 1
        if new is BreakerState.HALF_OPEN:
            self._trials = self._trial_successes = 0
        if new is BreakerState.CLOSED:
            self._outcomes.clear()
            self._consecutive = 0
        log.warning("circuit %s: %s -> %s", self.name, old.name, new.name)
        self._publish_state()

    def _publish_state(self) -> None:
        if self.metrics is not None:
            self.metrics.breaker_state(self.name, int(self._state))

    def is_failure(self, exc: BaseException) -> bool:
        return isinstance(exc, self.failure_on) and not isinstance(exc, self.ignore)

    # permission and outcomes -------------------------------------------------------------------------------
    def acquire(self) -> None:
        """Raise CircuitOpenError unless a call may go ahead now. Pair with on_success/on_failure."""
        with self._lock:
            self._maybe_half_open()
            if self._state is BreakerState.OPEN or (
                self._state is BreakerState.HALF_OPEN and self._trials >= self.half_open_max_calls
            ):
                self.rejected += 1
                if self.metrics is not None:
                    self.metrics.rejected("breaker", self.name)
                retry_in = self.reset_timeout - (self.clock() - self._opened_at)
                raise CircuitOpenError(self.name, retry_in if self._state is BreakerState.OPEN else 0.0)
            if self._state is BreakerState.HALF_OPEN:
                self._trials += 1

    def on_success(self) -> None:
        with self._lock:
            if self._state is BreakerState.HALF_OPEN:
                self._trials = max(self._trials - 1, 0)
                self._trial_successes += 1
                if self._trial_successes >= self.success_threshold:
                    self._transition(BreakerState.CLOSED)
                return
            self._consecutive = 0
            self._outcomes.append(False)

    def on_failure(self, exc: BaseException | None = None) -> None:
        with self._lock:
            self.last_error = f"{type(exc).__name__}: {exc}"[:200] if exc is not None else "failure"
            if self._state is BreakerState.HALF_OPEN:
                self._transition(BreakerState.OPEN)
                return
            if self._state is BreakerState.OPEN:
                return
            self._consecutive += 1
            self._outcomes.append(True)
            failures = sum(self._outcomes)
            by_rate = len(self._outcomes) >= self.min_calls and failures / len(self._outcomes) >= self.failure_rate
            if self._consecutive >= self.failure_threshold or by_rate:
                self._transition(BreakerState.OPEN)

    def _settle(self, exc: BaseException | None) -> None:
        if exc is None or not self.is_failure(exc):
            self.on_success()
        else:
            self.on_failure(exc)

    # calling ----------------------------------------------------------------------------------------------
    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        self.acquire()
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:
            self._settle(exc)
            raise
        self._settle(None)
        return result

    async def acall(self, fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any) -> T:
        self.acquire()
        try:
            result = await fn(*args, **kwargs)
        except BaseException as exc:
            self._settle(exc)
            raise
        self._settle(None)
        return result

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return _decorate(self, fn)

    def reset(self) -> None:
        with self._lock:
            self._transition(BreakerState.CLOSED)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = self.state
            failures = sum(self._outcomes)
            retry_in = (
                max(self.reset_timeout - (self.clock() - self._opened_at), 0.0) if state is BreakerState.OPEN else 0.0
            )
            return {
                "name": self.name,
                "state": state.name,
                "consecutive_failures": self._consecutive,
                "window_calls": len(self._outcomes),
                "window_failures": failures,
                "rejected": self.rejected,
                "opened": self.opened_count,
                "retry_in_s": round(retry_in, 2),
                "last_error": self.last_error,
            }


# Bulkhead -----------------------------------------------------------------------------------------------------
class Bulkhead:
    """At most `max_concurrent` calls in flight, shared by threads and coroutines. A caller waits up to
    `max_wait` seconds for a free slot, then gets BulkheadFullError (0 means reject at once)."""

    def __init__(
        self, name: str, max_concurrent: int = 10, max_wait: float = 0.0, metrics: Metrics | None = None
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be at least 1")
        self.name = name
        self.max_concurrent = max_concurrent
        self.max_wait = max_wait
        self.metrics = metrics
        self._cond = threading.Condition()
        self.in_flight = 0
        self.rejected = 0

    def _try_enter(self) -> bool:
        if self.in_flight < self.max_concurrent:
            self.in_flight += 1
            return True
        return False

    def _reject(self) -> BulkheadFullError:
        self.rejected += 1
        if self.metrics is not None:
            self.metrics.rejected("bulkhead", self.name)
        return BulkheadFullError(self.name, self.max_concurrent)

    def acquire(self) -> None:
        with self._cond:
            deadline = time.monotonic() + self.max_wait
            while not self._try_enter():
                left = deadline - time.monotonic()
                if left <= 0:
                    raise self._reject()
                self._cond.wait(left)

    async def aacquire(self) -> None:
        deadline = time.monotonic() + self.max_wait
        while True:
            with self._cond:
                if self._try_enter():
                    return
                left = deadline - time.monotonic()
                if left <= 0:
                    raise self._reject()
            await asyncio.sleep(min(0.01, left))

    def release(self) -> None:
        with self._cond:
            self.in_flight = max(self.in_flight - 1, 0)
            self._cond.notify()

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        self.acquire()
        try:
            return fn(*args, **kwargs)
        finally:
            self.release()

    async def acall(self, fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any) -> T:
        await self.aacquire()
        try:
            return await fn(*args, **kwargs)
        finally:
            self.release()

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return _decorate(self, fn)

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "in_flight": self.in_flight,
            "max_concurrent": self.max_concurrent,
            "rejected": self.rejected,
        }


# Retry --------------------------------------------------------------------------------------------------------
@dataclass
class Retry:
    """Up to `max_attempts` attempts with exponential back-off: before attempt n+1 it sleeps a random time
    in [0, min(max_delay, base_delay * multiplier**(n-1))] ("full jitter"), or exactly that cap with
    jitter="none". Only exceptions in `retry_on`, or for which `retry_if` returns True, are retried; any
    other exception (an open circuit or a full bulkhead included, unless you list them) ends the call."""

    max_attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 30.0
    multiplier: float = 2.0
    jitter: str = "full"
    retry_on: ExcTypes = (RetryableError,)
    retry_if: Callable[[BaseException], bool] | None = None
    name: str = "retry"
    metrics: Metrics | None = None
    sleep: Callable[[float], None] = time.sleep
    async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.jitter not in ("full", "none"):
            raise ValueError("jitter must be 'full' or 'none'")

    def cap(self, attempt: int) -> float:
        """The back-off ceiling after failed attempt number `attempt` (1-based)."""
        return min(self.max_delay, self.base_delay * self.multiplier ** (attempt - 1))

    def delay(self, attempt: int) -> float:
        cap = self.cap(attempt)
        return self.rng.uniform(0.0, cap) if self.jitter == "full" else cap

    def retryable(self, exc: BaseException) -> bool:
        if isinstance(exc, self.retry_on):
            return True
        return self.retry_if is not None and bool(self.retry_if(exc))

    def _next(self, attempt: int, exc: BaseException) -> float:
        if attempt >= self.max_attempts or not self.retryable(exc):
            raise exc
        if self.metrics is not None:
            self.metrics.retried(self.name)
        return self.delay(attempt)

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        attempt = 0
        while True:
            attempt += 1
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - re-raised by _next unless retryable
                self.sleep(self._next(attempt, exc))

    async def acall(self, fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any) -> T:
        attempt = 0
        while True:
            attempt += 1
            try:
                return await fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                await self.async_sleep(self._next(attempt, exc))

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return _decorate(self, fn)


# Timeout ------------------------------------------------------------------------------------------------------
class Timeout:
    """Gives up waiting after `seconds` with CallTimeoutError. Coroutines are cancelled; a plain function
    runs in a worker thread that is left to finish on its own (Python cannot kill a thread), so use it
    for calls that have no timeout of their own, such as a model download."""

    def __init__(self, seconds: float, name: str = "call", max_workers: int = 4) -> None:
        self.seconds = seconds
        self.name = name
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=f"timeout-{name}")

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        future = self._pool.submit(fn, *args, **kwargs)
        try:
            return future.result(timeout=self.seconds)
        except FutureTimeout:
            future.cancel()
            raise CallTimeoutError(self.name, self.seconds) from None

    async def acall(self, fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any) -> T:
        try:
            return await asyncio.wait_for(fn(*args, **kwargs), self.seconds)
        except TimeoutError:
            raise CallTimeoutError(self.name, self.seconds) from None

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return _decorate(self, fn)


def call_with_timeout[R](seconds: float, fn: Callable[..., R], *args: Any, name: str = "call", **kwargs: Any) -> R:
    """One-off form of Timeout for a single call."""
    guard = Timeout(seconds, name, max_workers=1)
    try:
        return guard.call(fn, *args, **kwargs)
    finally:
        guard._pool.shutdown(wait=False)


# Rate limiter -------------------------------------------------------------------------------------------------
class RateLimiter:
    """Token bucket: `rate` permits a second, bursts up to `burst`. A caller waits up to `max_wait` seconds
    for a permit, then gets RateLimitedError. Keeps a client inside a provider's published quota."""

    def __init__(
        self,
        name: str,
        rate: float,
        burst: int = 1,
        max_wait: float = 0.0,
        metrics: Metrics | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if rate <= 0 or burst < 1:
            raise ValueError("rate must be positive and burst at least 1")
        self.name, self.rate, self.burst, self.max_wait = name, rate, burst, max_wait
        self.metrics, self.clock, self.sleep = metrics, clock, sleep
        self._lock = threading.Lock()
        self._tokens = float(burst)
        self._stamp = clock()
        self.rejected = 0

    def _reserve(self) -> float:
        """Take a permit now (0) or say how long until one is free."""
        with self._lock:
            now = self.clock()
            self._tokens = min(self.burst, self._tokens + (now - self._stamp) * self.rate)
            self._stamp = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return 0.0
            return (1.0 - self._tokens) / self.rate

    def try_acquire(self) -> bool:
        """Take a permit if one is free now; never waits, counts a refusal."""
        if self._reserve() > 0:
            self.rejected += 1
            if self.metrics is not None:
                self.metrics.rejected("rate_limiter", self.name)
            return False
        return True

    def status(self) -> tuple[int, float, float]:
        """(permits left now, seconds until the next permit, seconds until the bucket is full again)."""
        with self._lock:
            tokens = min(self.burst, self._tokens + (self.clock() - self._stamp) * self.rate)
        next_in = 0.0 if tokens >= 1.0 else (1.0 - tokens) / self.rate
        return int(tokens), next_in, (self.burst - tokens) / self.rate

    def headers(self, policy: str = "default") -> dict[str, str]:
        """IETF RateLimit header fields (draft-ietf-httpapi-ratelimit-headers): the policy (quota q over a
        window of w seconds) and the current state (r permits remaining, t seconds until the quota is full)."""
        remaining, _, full_in = self.status()
        window = max(math.ceil(self.burst / self.rate), 1)
        return {
            "RateLimit-Policy": f'"{policy}";q={self.burst};w={window}',
            "RateLimit": f'"{policy}";r={remaining};t={math.ceil(full_in)}',
        }

    def retry_after(self) -> int:
        """Whole seconds until a permit is free (at least 1), for a Retry-After header."""
        return max(math.ceil(self.status()[1]), 1)

    def acquire(self) -> None:
        waited = 0.0
        while (need := self._reserve()) > 0:
            if waited + need > self.max_wait:
                self.rejected += 1
                if self.metrics is not None:
                    self.metrics.rejected("rate_limiter", self.name)
                raise RateLimitedError(self.name)
            self.sleep(need)
            waited += need

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        self.acquire()
        return fn(*args, **kwargs)

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return self.call(fn, *args, **kwargs)

        return wrapper


# Composition --------------------------------------------------------------------------------------------------
@dataclass
class Policy:
    """retry( breaker( bulkhead( timeout( fn ) ) ) ); any part may be left out."""

    breaker: CircuitBreaker | None = None
    bulkhead: Bulkhead | None = None
    retry: Retry | None = None
    timeout: Timeout | None = None

    def call(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        def once() -> T:
            inner: Callable[[], T] = functools.partial(fn, *args, **kwargs)
            if self.timeout is not None:
                inner = functools.partial(self.timeout.call, inner)
            if self.bulkhead is not None:
                inner = functools.partial(self.bulkhead.call, inner)
            if self.breaker is not None:
                return self.breaker.call(inner)
            return inner()

        return self.retry.call(once) if self.retry is not None else once()

    async def acall(self, fn: Callable[..., Awaitable[T]], *args: Any, **kwargs: Any) -> T:
        async def once() -> T:
            async def inner() -> T:
                if self.timeout is not None:
                    return await self.timeout.acall(fn, *args, **kwargs)
                return await fn(*args, **kwargs)

            async def guarded() -> T:
                return await self.bulkhead.acall(inner) if self.bulkhead is not None else await inner()

            return await self.breaker.acall(guarded) if self.breaker is not None else await guarded()

        return await self.retry.acall(once) if self.retry is not None else await once()

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return _decorate(self, fn)


# Guarded clients (Redis and the like) --------------------------------------------------------------------------
class GuardedClient:
    """Proxies a client (redis-py or a fake) so every method call goes through a circuit breaker, and an
    optional bulkhead. `safe()` is the one degrade rule for optional stores: on any failure, or while the
    circuit is open, it logs, counts and returns a default instead of raising."""

    def __init__(self, client: Any, breaker: CircuitBreaker, bulkhead: Bulkhead | None = None) -> None:
        self.client = client
        self.breaker = breaker
        self.bulkhead = bulkhead
        self.policy = Policy(breaker=breaker, bulkhead=bulkhead)
        self.degraded = 0

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self.client, name)
        if not callable(attr):
            return attr

        def guarded(*args: Any, **kwargs: Any) -> Any:
            return self.policy.call(attr, *args, **kwargs)

        return guarded

    def safe(self, method: str, *args: Any, default: Any = None, **kwargs: Any) -> Any:
        try:
            return getattr(self, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - optional store: degrade, never fail the caller
            self.degraded += 1
            if self.breaker.metrics is not None:
                self.breaker.metrics.count(f"{self.breaker.name}.{method}", "degraded")
            log.warning("%s %s failed, degrading: %s", self.breaker.name, method, exc)
            return default


def guard_redis(
    client: Any,
    metrics: Metrics | None = None,
    name: str = "redis",
    reset_timeout: float = 15.0,
    failure_threshold: int = 3,
) -> GuardedClient | None:
    """Wrap a Redis client once (None stays None; an already guarded client is returned as it is)."""
    if client is None or isinstance(client, GuardedClient):
        return client
    return GuardedClient(
        client, CircuitBreaker(name, failure_threshold=failure_threshold, reset_timeout=reset_timeout, metrics=metrics)
    )


def breakers_of(*sources: Any) -> list[CircuitBreaker]:
    """Collect breakers from objects that are breakers, guarded clients, or have a `breakers` attribute."""
    found: list[CircuitBreaker] = []
    for source in sources:
        if source is None:
            continue
        if isinstance(source, CircuitBreaker):
            found.append(source)
        elif isinstance(source, GuardedClient):
            found.append(source.breaker)
        elif isinstance(source, Iterable) and not isinstance(source, str | bytes | dict):
            found.extend(breakers_of(*source))
        else:
            found.extend(breakers_of(getattr(source, "breakers", None)))
    unique: dict[int, CircuitBreaker] = {id(b): b for b in found}
    return list(unique.values())
