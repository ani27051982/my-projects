# Author: Animesh Kumar Dubey
"""Two models as one: takeover, resting after failures, limits in calls, time and tokens."""

import threading

import pytest
import redis
from pydantic import BaseModel

import app.failover as failover
from app.budget import TokenBudget, TokenBudgetExceededError
from app.context import call_context, current
from app.failover import FAILURES_TO_OPEN, FailoverModel, ModelRoute
from app.providers import AIProviderError, ModelAnswerError


class Answer(BaseModel):
    text: str


class Model:
    def __init__(self, name, error=None):
        self.model_name = name
        self.error = error
        self.timeouts = []

    def generate(self, system, user, response_type, *, timeout=None):
        self.timeouts.append(timeout)
        if self.error:
            raise self.error
        return response_type(text=self.model_name)


class Store:
    """The few Redis commands the budget uses."""

    def __init__(self, broken=False):
        self.values, self.expiry, self.broken = {}, {}, broken

    def get(self, key):
        if self.broken:
            raise redis.ConnectionError("away")
        return self.values.get(key)

    def pipeline(self):
        return self

    def incrby(self, key, amount):
        self.values[key] = self.values.get(key, 0) + amount

    def expire(self, key, seconds):
        self.expiry[key] = seconds

    def execute(self):
        if self.broken:
            raise redis.ConnectionError("away")


def pair(primary, backup, budget=None, **options):
    routes = [ModelRoute("primary", primary)]
    if backup:
        routes.append(ModelRoute("backup", backup))
    return FailoverModel(routes, budget or TokenBudget(Store(), 1_000), **options)


DOWN = AIProviderError("Model provider request failed")


def test_the_first_model_answers_while_it_can():
    primary, backup = Model("first"), Model("second")
    model = pair(primary, backup)
    assert model.generate("s", "u", Answer).text == "first"
    assert backup.timeouts == []
    assert model.model_name == "first or second"


@pytest.mark.parametrize("error", [DOWN, ModelAnswerError("not the required schema")])
def test_the_second_model_takes_over(error):
    assert pair(Model("first", error), Model("second")).generate("s", "u", Answer).text == "second"


def test_a_failing_model_rests_and_comes_back():
    primary, backup = Model("first", DOWN), Model("second")
    routes = [ModelRoute("primary", primary, open_for=0.05), ModelRoute("backup", backup)]
    model = FailoverModel(routes, TokenBudget(Store(), 1_000))
    for _ in range(FAILURES_TO_OPEN + 3):
        assert model.generate("s", "u", Answer).text == "second"
    assert len(primary.timeouts) == FAILURES_TO_OPEN  # Not asked any more.
    assert routes[0].breaker.current_state == "open"
    primary.error = None
    threading.Event().wait(0.1)
    assert model.generate("s", "u", Answer).text == "first"
    assert routes[0].breaker.current_state == "closed"


def test_wrong_answers_do_not_make_a_model_rest():
    primary = Model("first", ModelAnswerError("bad"))
    model = pair(primary, Model("second"))
    for _ in range(FAILURES_TO_OPEN * 2):
        model.generate("s", "u", Answer)
    assert len(primary.timeouts) == FAILURES_TO_OPEN * 2


def test_when_both_fail_the_last_reason_counts():
    with pytest.raises(AIProviderError, match="second is down"):
        pair(Model("first", DOWN), Model("second", AIProviderError("second is down"))).generate(
            "s", "u", Answer
        )
    alone = pair(Model("first", DOWN), None)
    for _ in range(FAILURES_TO_OPEN):
        with pytest.raises(AIProviderError, match="request failed"):
            alone.generate("s", "u", Answer)
    with pytest.raises(AIProviderError, match="primary model is resting"):
        alone.generate("s", "u", Answer)


def test_a_call_ends_with_its_step():
    primary, backup = Model("first", DOWN), Model("second")
    model = pair(primary, backup)
    with call_context("tenant-a", 20):
        model.generate("s", "u", Answer)
    assert 19 < primary.timeouts[0] <= 20
    with (
        call_context("tenant-a", 0.5),
        pytest.raises(AIProviderError, match="ran out of time"),
    ):
        model.generate("s", "u", Answer)
    assert len(primary.timeouts) == 1
    assert current() is None


def test_places_are_limited(monkeypatch):
    monkeypatch.setattr(failover, "WAIT_FOR_A_PLACE_SECONDS", 0.05)
    entered, leave = threading.Event(), threading.Event()

    class Slow(Model):
        def generate(self, *args, **kwargs):
            entered.set()
            leave.wait(5)
            return super().generate(*args, **kwargs)

    model = pair(Slow("first"), None, at_once=1)
    busy = threading.Thread(target=model.generate, args=("s", "u", Answer))
    busy.start()
    entered.wait(5)
    with pytest.raises(AIProviderError, match="Too many"):
        model.generate("s", "u", Answer)
    leave.set()
    busy.join()
    assert model.generate("s", "u", Answer).text == "first"  # The place is free again.


def test_at_least_one_model_is_needed():
    with pytest.raises(ValueError, match="At least one"):
        FailoverModel([], TokenBudget(Store(), 1))


def test_a_tenant_stops_at_its_budget_and_starts_again_next_hour():
    now = [7_200.0]
    store = Store()
    budget = TokenBudget(store, 1_000, clock=lambda: now[0])
    primary = Model("first")
    model = pair(primary, None, budget)
    with call_context("tenant-a", 60):
        budget.spend(600)
        budget.check()
        budget.spend(400)
        with pytest.raises(TokenBudgetExceededError):
            model.generate("s", "u", Answer)
        assert primary.timeouts == []
    with call_context("tenant-b", 60):
        budget.check()
    now[0] += 3_600
    with call_context("tenant-a", 60):
        assert model.generate("s", "u", Answer).text == "first"
    assert store.expiry == {"tokens:tenant-a:2": 7_200}


def test_no_budget_applies_outside_an_investigation():
    store = Store()
    budget = TokenBudget(store, 1)
    budget.spend(50)
    budget.check()
    with call_context("tenant-a", 60):
        budget.spend(0)
    assert store.values == {}


def test_without_redis_the_work_goes_on(caplog):
    budget = TokenBudget(Store(broken=True), 1)
    with call_context("tenant-a", 60):
        budget.check()
        budget.spend(10)
    assert "not checked" in caplog.text and "10 tokens not counted" in caplog.text


def test_budget_from_environment(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:1/0")
    monkeypatch.delenv("TOKENS_PER_TENANT_HOUR", raising=False)
    assert TokenBudget.from_environment()._per_hour == 200_000
    monkeypatch.setenv("TOKENS_PER_TENANT_HOUR", "5")
    assert TokenBudget.from_environment()._per_hour == 5
