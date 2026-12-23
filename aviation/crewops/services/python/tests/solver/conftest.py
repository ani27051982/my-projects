"""Shared fixtures for the recovery-solver tests."""

# Author: Animesh Kumar Dubey
import pytest
from solver_helpers import make_scenario


class FakeRedis:
    """Just enough of redis-py for the solve lock and idempotency keys."""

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
        return self.data.get(name)

    def eval(self, script, numkeys, key, token):
        assert "redis.call('get'" in script and numkeys == 1
        if self.data.get(key) == token:
            del self.data[key]
            return 1
        return 0


@pytest.fixture(scope="session")
def scenario():
    return make_scenario()


@pytest.fixture
def fake_redis():
    return FakeRedis()
