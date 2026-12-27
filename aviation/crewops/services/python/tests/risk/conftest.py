"""Shared fixtures for the risk-engine tests."""

# Author: Animesh Kumar Dubey
import fnmatch

import pandas as pd
import pytest

from crewops.data import crews as cr
from crewops.data import network_sim as ns
from crewops.risk.engine import RiskEngine


class FakeRedis:
    """Just enough of redis-py for the board and the solve lock (no expiry clock)."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    def set(self, name, value, ex=None, nx=False):
        if nx and name in self.data:
            return None
        self.data[name] = value
        if ex is not None:
            self.ttl[name] = ex
        return True

    def get(self, name):
        value = self.data.get(name)
        return value.encode() if isinstance(value, str) else value

    def delete(self, name):
        return int(self.data.pop(name, None) is not None)

    def keys(self, pattern="*"):
        return [k for k in self.data if fnmatch.fnmatch(k, pattern)]

    def eval(self, script, numkeys, key, token):
        assert "redis.call('get'" in script and numkeys == 1
        if self.data.get(key) == token:
            return self.delete(key)
        return 0


@pytest.fixture
def fake_redis():
    return FakeRedis()


@pytest.fixture(scope="session")
def risk_world():
    net = ns.build_network(ns.NetworkConfig(seed=7, days=3))
    return net, cr.build_world(net)


@pytest.fixture(scope="session")
def storm_day(risk_world):
    net, _ = risk_world
    return ns.simulate_day(net, 1, [ns.Storm("ATL", 15, 4, 120.0)])


@pytest.fixture(scope="session")
def engine(risk_world):
    return RiskEngine(risk_world[1], paths=500)


@pytest.fixture(scope="session")
def forecast(storm_day):
    before = storm_day.planned["sched_dep"].min() - pd.Timedelta(hours=3)
    return ns.forecast_payload(storm_day.forecasts, "storm-run", as_of=before)
