# Author: Animesh Kumar Dubey
"""Small stand-ins for Kafka, for cases a real broker cannot be asked to produce."""

import json


class Msg:
    def __init__(self, value, error=None, topic="corridor.attempt-outcomes", key=b"k"):
        self._value = json.dumps(value).encode() if isinstance(value, dict) else value
        self._error, self._topic, self._key = error, topic, key

    def value(self):
        return self._value

    def error(self):
        return self._error

    def topic(self):
        return self._topic

    def key(self):
        return self._key


class FakeConsumer:
    def __init__(self, *messages):
        self.messages = list(messages)
        self.commits = 0
        self.closed = False
        self.topics = None

    def subscribe(self, topics, on_assign):
        self.topics = topics
        on_assign(self, [])

    def poll(self, timeout):
        return self.messages.pop(0) if self.messages else None

    def commit(self, *, asynchronous):
        self.commits += 1

    def close(self):
        self.closed = True


class FakeProducer:
    def __init__(self, stuck=False):
        self.sent = []
        self.stuck = stuck

    def produce(self, topic, value, key, headers):
        self.sent.append((topic, value, key, headers))

    def flush(self, timeout):
        return 1 if self.stuck else 0
