# Author: Animesh Kumar Dubey
"""Circuit breaker, bulkhead, retry, timeout, rate limiter and their composition."""

import asyncio
import random
import threading
import time

import pytest
from fastapi.testclient import TestClient

from crewops.common.resilience import (
    BreakerState,
    Bulkhead,
    BulkheadFullError,
    CallTimeoutError,
    CircuitBreaker,
    CircuitOpenError,
    GuardedClient,
    Policy,
    RateLimitedError,
    RateLimiter,
    Retry,
    RetryableError,
    Timeout,
    breakers_of,
    call_with_timeout,
    guard_redis,
)
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Boom(RetryableError):
    pass


def fail():
    raise Boom("down")


def ok():
    return "ok"


def gauge(metrics: Metrics, name: str) -> float:
    return metrics.registry.get_sample_value(
        "crewops_circuit_breaker_state", {"service": metrics.service, "breaker": name}
    )


# Circuit breaker ----------------------------------------------------------------------------------------------
def test_breaker_opens_after_consecutive_failures_and_rejects_fast():
    clock, metrics = Clock(), Metrics("t")
    breaker = CircuitBreaker("svc", failure_threshold=3, reset_timeout=10, clock=clock, metrics=metrics)
    assert breaker.state is BreakerState.CLOSED and gauge(metrics, "svc") == 0
    for _ in range(3):
        with pytest.raises(Boom):
            breaker.call(fail)
    assert breaker.state is BreakerState.OPEN and gauge(metrics, "svc") == 1
    calls = []
    started = time.perf_counter()
    with pytest.raises(CircuitOpenError) as err:
        breaker.call(lambda: calls.append(1))
    assert time.perf_counter() - started < 0.05 and calls == []
    assert err.value.retry_in == pytest.approx(10) and "open" in str(err.value)
    assert breaker.rejected == 1
    assert (
        metrics.registry.get_sample_value(
            "crewops_resilience_rejected_total", {"service": "t", "guard": "breaker", "name": "svc"}
        )
        == 1
    )
    snap = breaker.snapshot()
    assert snap["state"] == "OPEN" and snap["retry_in_s"] == 10 and "Boom" in snap["last_error"]


def test_breaker_half_open_after_cool_down_then_closes_on_success():
    clock, metrics = Clock(), Metrics("t")
    breaker = CircuitBreaker(
        "svc", failure_threshold=1, reset_timeout=5, success_threshold=2, clock=clock, metrics=metrics
    )
    with pytest.raises(Boom):
        breaker.call(fail)
    clock.advance(4.9)
    assert breaker.state is BreakerState.OPEN
    clock.advance(0.2)
    assert breaker.state is BreakerState.HALF_OPEN and gauge(metrics, "svc") == 2
    assert breaker.call(ok) == "ok"
    assert breaker.state is BreakerState.HALF_OPEN  # needs two trial successes
    assert breaker.call(ok) == "ok"
    assert breaker.state is BreakerState.CLOSED and gauge(metrics, "svc") == 0
    assert breaker.snapshot()["opened"] == 1


def test_breaker_reopens_on_half_open_failure_and_limits_trial_calls():
    clock = Clock()
    breaker = CircuitBreaker("svc", failure_threshold=1, reset_timeout=5, half_open_max_calls=1, clock=clock)
    with pytest.raises(Boom):
        breaker.call(fail)
    clock.advance(5)
    breaker.acquire()  # the single trial call is in flight
    with pytest.raises(CircuitOpenError) as err:
        breaker.acquire()
    assert err.value.retry_in == 0
    breaker.on_failure(Boom("still down"))
    assert breaker.state is BreakerState.OPEN and breaker.opened_count == 2
    breaker.on_failure()  # a late failure while open changes nothing
    breaker.on_success()  # nor does a late success
    assert breaker.state is BreakerState.OPEN
    breaker.reset()
    assert breaker.state is BreakerState.CLOSED


def test_breaker_opens_on_failure_rate_window():
    breaker = CircuitBreaker("svc", failure_threshold=100, failure_rate=0.5, window=10, min_calls=10)
    pattern = [True, False] * 4 + [True]  # alternating: never three in a row
    for failing in pattern:
        with pytest.raises(Boom) if failing else _nothing():
            breaker.call(fail if failing else ok)
    assert breaker.state is BreakerState.CLOSED  # only 9 calls so far
    with pytest.raises(Boom):
        breaker.call(fail)
    assert breaker.state is BreakerState.OPEN


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_breaker_ignores_errors_it_does_not_count():
    breaker = CircuitBreaker("svc", failure_threshold=1, failure_on=(ConnectionError,), ignore=(BrokenPipeError,))
    with pytest.raises(ValueError):
        breaker.call(lambda: (_ for _ in ()).throw(ValueError("caller bug")))
    with pytest.raises(BrokenPipeError):
        breaker.call(lambda: (_ for _ in ()).throw(BrokenPipeError()))
    assert breaker.state is BreakerState.CLOSED
    with pytest.raises(ConnectionError):
        breaker.call(lambda: (_ for _ in ()).throw(ConnectionError()))
    assert breaker.state is BreakerState.OPEN


def test_breaker_as_decorator_sync_and_async():
    clock = Clock()
    breaker = CircuitBreaker("svc", failure_threshold=1, reset_timeout=1, clock=clock)

    @breaker
    def sync_call(x):
        if x < 0:
            raise Boom("neg")
        return x * 2

    @breaker
    async def async_call(x):
        if x < 0:
            raise Boom("neg")
        return x + 1

    assert sync_call(2) == 4 and asyncio.run(async_call(2)) == 3
    with pytest.raises(Boom):
        asyncio.run(async_call(-1))
    with pytest.raises(CircuitOpenError):
        sync_call(1)
    clock.advance(1)
    assert asyncio.run(async_call(1)) == 2 and breaker.state is BreakerState.CLOSED
    assert sync_call.__name__ == "sync_call"


def test_breaker_is_thread_safe():
    breaker = CircuitBreaker("svc", failure_threshold=10_000, window=50, min_calls=10_000)
    errors = []

    def worker():
        for k in range(500):
            try:
                breaker.call(ok if k % 2 else fail)
            except Boom:
                pass
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and breaker.snapshot()["window_calls"] == 50


def test_breaker_rejects_bad_settings():
    with pytest.raises(ValueError):
        CircuitBreaker("x", failure_threshold=0)
    with pytest.raises(ValueError):
        CircuitBreaker("x", failure_rate=1.5)


# Bulkhead -----------------------------------------------------------------------------------------------------
def test_bulkhead_rejects_when_full_sync():
    metrics = Metrics("t")
    bulkhead = Bulkhead("db", max_concurrent=2, metrics=metrics)
    inside, release = threading.Barrier(3), threading.Event()

    def slow():
        inside.wait()
        release.wait(5)
        return "done"

    results = []
    threads = [threading.Thread(target=lambda: results.append(bulkhead.call(slow))) for _ in range(2)]
    for t in threads:
        t.start()
    inside.wait()
    assert bulkhead.in_flight == 2
    with pytest.raises(BulkheadFullError):
        bulkhead.call(ok)
    release.set()
    for t in threads:
        t.join()
    assert results == ["done", "done"] and bulkhead.in_flight == 0 and bulkhead.call(ok) == "ok"
    assert bulkhead.snapshot() == {"name": "db", "in_flight": 0, "max_concurrent": 2, "rejected": 1}
    assert (
        metrics.registry.get_sample_value(
            "crewops_resilience_rejected_total", {"service": "t", "guard": "bulkhead", "name": "db"}
        )
        == 1
    )


def test_bulkhead_waits_for_a_slot_within_max_wait():
    bulkhead = Bulkhead("db", max_concurrent=1, max_wait=2.0)
    bulkhead.acquire()
    threading.Timer(0.05, bulkhead.release).start()
    assert bulkhead.call(ok) == "ok"  # got the slot once it was released


def test_bulkhead_rejects_when_full_async():
    bulkhead = Bulkhead("llm", max_concurrent=2, max_wait=0.0)

    async def slow(gate):
        await gate.wait()
        return 1

    async def scenario():
        gate = asyncio.Event()
        tasks = [asyncio.create_task(bulkhead.acall(slow, gate)) for _ in range(2)]
        await asyncio.sleep(0.01)
        with pytest.raises(BulkheadFullError):
            await bulkhead.acall(slow, gate)
        gate.set()
        return sum(await asyncio.gather(*tasks))

    assert asyncio.run(scenario()) == 2 and bulkhead.in_flight == 0


def test_bulkhead_async_waits_and_decorates():
    bulkhead = Bulkhead("llm", max_concurrent=1, max_wait=1.0)

    @bulkhead
    async def work(x):
        await asyncio.sleep(0.02)
        return x

    async def scenario():
        return await asyncio.gather(work(1), work(2))

    assert asyncio.run(scenario()) == [1, 2]
    with pytest.raises(ValueError):
        Bulkhead("x", max_concurrent=0)


# Retry --------------------------------------------------------------------------------------------------------
def test_retry_respects_max_attempts_and_reraises_last_error():
    sleeps, calls, metrics = [], [], Metrics("t")
    retry = Retry(max_attempts=3, base_delay=1, sleep=sleeps.append, rng=random.Random(1), metrics=metrics, name="api")

    def always():
        calls.append(1)
        raise Boom(f"attempt {len(calls)}")

    with pytest.raises(Boom, match="attempt 3"):
        retry.call(always)
    assert len(calls) == 3 and len(sleeps) == 2
    assert metrics.registry.get_sample_value("crewops_resilience_retries_total", {"service": "t", "name": "api"}) == 2


def test_retry_stops_at_once_on_non_retryable_errors():
    calls = []

    def bad():
        calls.append(1)
        raise ValueError("bad input")

    with pytest.raises(ValueError):
        Retry(max_attempts=5, sleep=lambda s: None).call(bad)
    assert calls == [1]
    # an open circuit is never retried either
    refused = []

    def open_circuit():
        refused.append(1)
        raise CircuitOpenError("x", 1)

    with pytest.raises(CircuitOpenError):
        Retry(max_attempts=5, retry_on=(Boom,), sleep=lambda s: None).call(open_circuit)
    assert refused == [1]


def test_retry_if_predicate_and_eventual_success():
    replies = iter([TimeoutError(), ConnectionError(), "fine"])

    def flaky():
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    retry = Retry(
        max_attempts=3, retry_on=(), retry_if=lambda e: isinstance(e, OSError | TimeoutError), sleep=lambda s: None
    )
    assert retry.call(flaky) == "fine"


@pytest.mark.parametrize("seed", range(5))
def test_full_jitter_stays_within_exponential_bounds(seed):
    retry = Retry(base_delay=0.5, max_delay=4.0, multiplier=2.0, rng=random.Random(seed))
    for attempt in range(1, 10):
        cap = min(4.0, 0.5 * 2 ** (attempt - 1))
        assert retry.cap(attempt) == cap
        draws = [retry.delay(attempt) for _ in range(200)]
        assert all(0.0 <= d <= cap for d in draws)
        assert max(draws) > cap * 0.5  # really spread over the range, not stuck at zero
    exact = Retry(base_delay=0.5, max_delay=4.0, jitter="none")
    assert [exact.delay(a) for a in range(1, 6)] == [0.5, 1.0, 2.0, 4.0, 4.0]


def test_retry_async_and_decorator():
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    state = {"n": 0}
    retry = Retry(max_attempts=3, jitter="none", base_delay=0.1, async_sleep=fake_sleep)

    @retry
    async def flaky():
        state["n"] += 1
        if state["n"] < 3:
            raise Boom("again")
        return state["n"]

    assert asyncio.run(flaky()) == 3 and sleeps == [0.1, 0.2]

    @Retry(max_attempts=2, sleep=lambda s: None)
    def sync_flaky():
        state["n"] += 1
        raise Boom("no")

    with pytest.raises(Boom):
        sync_flaky()


def test_retry_rejects_bad_settings():
    with pytest.raises(ValueError):
        Retry(max_attempts=0)
    with pytest.raises(ValueError):
        Retry(jitter="decorrelated")


# Timeout ------------------------------------------------------------------------------------------------------
def test_timeout_sync_and_async():
    guard = Timeout(0.05, "slow")
    with pytest.raises(CallTimeoutError) as err:
        guard.call(time.sleep, 0.5)
    assert isinstance(err.value, TimeoutError) and err.value.seconds == 0.05
    assert guard.call(lambda: 7) == 7

    @Timeout(0.05, "coro")
    async def slow():
        await asyncio.sleep(1)

    @Timeout(1.0, "coro")
    async def quick():
        return 3

    with pytest.raises(CallTimeoutError):
        asyncio.run(slow())
    assert asyncio.run(quick()) == 3
    assert call_with_timeout(1.0, lambda a, b: a + b, 1, 2) == 3

    @Timeout(1.0)
    def plain(x):
        return x

    assert plain(4) == 4


# Rate limiter -------------------------------------------------------------------------------------------------
def test_rate_limiter_bucket_waits_then_rejects():
    clock, sleeps, metrics = Clock(), [], Metrics("t")

    def sleep(s):
        sleeps.append(s)
        clock.advance(s)

    limiter = RateLimiter("awc", rate=2.0, burst=2, max_wait=1.0, clock=clock, sleep=sleep, metrics=metrics)
    assert limiter.call(ok) == "ok" and limiter.call(ok) == "ok" and sleeps == []
    limiter.acquire()  # third permit: waits half a second
    assert sleeps == [pytest.approx(0.5)]
    strict = RateLimiter("awc2", rate=1.0, burst=1, max_wait=0.0, clock=clock, metrics=metrics)
    strict.acquire()
    with pytest.raises(RateLimitedError):
        strict.acquire()
    assert strict.rejected == 1

    @RateLimiter("deco", rate=100.0, burst=5)
    def limited(x):
        return x

    assert limited(9) == 9
    with pytest.raises(ValueError):
        RateLimiter("x", rate=0)


# Composition, guarded clients and the web endpoint ------------------------------------------------------------
def test_policy_retries_until_breaker_opens_then_stops():
    clock = Clock()
    breaker = CircuitBreaker("api", failure_threshold=2, reset_timeout=30, clock=clock)
    calls = []

    def down():
        calls.append(1)
        raise Boom("down")

    policy = Policy(
        breaker=breaker,
        bulkhead=Bulkhead("api", 2),
        retry=Retry(max_attempts=5, sleep=lambda s: None),
        timeout=Timeout(1.0, "api"),
    )
    with pytest.raises(CircuitOpenError):
        policy.call(down)
    assert len(calls) == 2  # third attempt refused by the open breaker, which is not retried
    assert Policy().call(ok) == "ok"

    @Policy(retry=Retry(max_attempts=2, sleep=lambda s: None))
    def decorated():
        return "deco"

    assert decorated() == "deco"


def test_policy_async():
    breaker = CircuitBreaker("api", failure_threshold=1)
    policy = Policy(
        breaker=breaker,
        bulkhead=Bulkhead("api", 1),
        timeout=Timeout(1.0, "api"),
        retry=Retry(max_attempts=2, async_sleep=_no_sleep),
    )

    async def answer(x):
        return x * 3

    async def down():
        raise Boom("down")

    assert asyncio.run(policy.acall(answer, 2)) == 6
    assert asyncio.run(Policy().acall(answer, 1)) == 3
    with pytest.raises(CircuitOpenError):
        asyncio.run(policy.acall(down))


async def _no_sleep(_):
    return None


class FlakyStore:
    def __init__(self):
        self.down = False
        self.data = {}
        self.version = "7"

    def get(self, key):
        if self.down:
            raise ConnectionError("store down")
        return self.data.get(key)

    def set(self, key, value):
        if self.down:
            raise ConnectionError("store down")
        self.data[key] = value
        return True


def test_guarded_client_degrades_and_short_circuits():
    metrics = Metrics("t")
    store = FlakyStore()
    guarded = guard_redis(store, metrics, name="redis-test", failure_threshold=2)
    assert guard_redis(guarded) is guarded and guard_redis(None) is None
    assert guarded.set("k", "v") is True and guarded.get("k") == "v" and guarded.version == "7"
    store.down = True
    assert guarded.safe("get", "k", default="miss") == "miss"
    assert guarded.safe("get", "k", default="miss") == "miss"
    assert guarded.breaker.state is BreakerState.OPEN
    with pytest.raises(CircuitOpenError):
        guarded.get("k")
    assert guarded.degraded == 2
    assert (
        metrics.registry.get_sample_value(
            "crewops_events_total", {"service": "t", "topic": "redis-test.get", "outcome": "degraded"}
        )
        == 2
    )
    plain = GuardedClient(store, CircuitBreaker("no-metrics"))
    assert plain.safe("get", "k") is None


def test_breakers_of_collects_from_many_shapes():
    a, b = CircuitBreaker("a"), CircuitBreaker("b")
    holder = type("Holder", (), {"breakers": [b]})()
    guarded = GuardedClient(object(), CircuitBreaker("c"))
    found = breakers_of(a, [a, holder], guarded, None, "text", {"x": 1})
    assert [x.name for x in found] == ["a", "b", "c"]


def test_health_breakers_endpoint():
    metrics = Metrics("svc")
    clock = Clock()
    breaker = CircuitBreaker("llm", failure_threshold=1, clock=clock, metrics=metrics)
    client = TestClient(base_app("svc", metrics, breakers=lambda: [breaker]))
    body = client.get("/health/breakers").json()
    assert body == {"status": "UP", "breakers": [breaker.snapshot()]}
    with pytest.raises(Boom):
        breaker.call(fail)
    body = client.get("/health/breakers").json()
    assert body["status"] == "DEGRADED" and body["breakers"][0]["state"] == "OPEN"
    assert client.get("/health/ready").status_code == 200  # an open breaker never fails readiness
    assert 'crewops_circuit_breaker_state{breaker="llm",service="svc"} 1.0' in client.get("/metrics").text
    assert TestClient(base_app("x", Metrics("x"))).get("/health/breakers").json() == {"status": "UP", "breakers": []}
    single = TestClient(base_app("y", Metrics("y"), breakers=breaker)).get("/health/breakers").json()
    assert single["breakers"][0]["name"] == "llm"


def test_rate_limiter_rejects_without_metrics():
    limiter = RateLimiter("bare", rate=1.0, burst=1, max_wait=0.0, clock=lambda: 0.0)
    limiter.acquire()
    with pytest.raises(RateLimitedError):
        limiter.acquire()
    assert limiter.rejected == 1 and limiter.retry_after() == 1
