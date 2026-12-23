# Author: Animesh Kumar Dubey
"""Who a piece of work is for and when it must end, readable from any call inside it."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class CallContext:
    tenant_id: str
    ends_at: float  # on time.monotonic()

    def seconds_left(self) -> float:
        return self.ends_at - time.monotonic()


_current: ContextVar[CallContext | None] = ContextVar("call_context", default=None)


def current() -> CallContext | None:
    return _current.get()


@contextmanager
def call_context(tenant_id: str, seconds: float) -> Iterator[CallContext]:
    context = CallContext(tenant_id, time.monotonic() + seconds)
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)
