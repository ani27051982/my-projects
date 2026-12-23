# Author: Animesh Kumar Dubey
"""Analytics consumer: writes every event to ClickHouse in batches.

It confirms events to Kafka only after ClickHouse has them. While ClickHouse is down it waits and
tries again; Kafka keeps the events meanwhile. An event that ClickHouse refuses goes to
corridor.analytics.dlq, and the rest of its batch is still stored.

Run with:  python -m app.analytics
"""

from __future__ import annotations

import json
import logging
import os
import signal
import time
from collections import defaultdict
from collections.abc import Callable

import httpx

from app import kafka
from app.clickhouse import ClickHouse
from app.telemetry import setup_logging

log = logging.getLogger("route-policy.analytics")

TABLE_OF = {
    "corridor.attempt-outcomes": "attempts",
    "corridor.payout-events": "payouts",
    "corridor.fx-observations": "fx_observations",
}
DEAD_LETTERS = "corridor.analytics.dlq"


class AnalyticsConsumer:
    def __init__(
        self,
        consumer: kafka.Consumer,
        store: ClickHouse,
        dead_letters: kafka.Producer,
        batch: int = 500,
        max_wait: float = 2.0,
        retry_after: float = 2.0,
    ) -> None:
        self.consumer = consumer
        self.store = store
        self.dead_letters = dead_letters
        self.batch = batch
        self.max_wait = max_wait
        self.retry_after = retry_after
        self.running = True
        self.pending: list[kafka.Message] = []
        self.stored = 0
        self.rejected = 0

    def run(self, until: Callable[[], bool] = lambda: False) -> None:
        self._patiently(self.store.create_tables)
        self.consumer.subscribe(list(TABLE_OF), on_assign=self.assigned)
        first_at = 0.0
        try:
            while self.running and not until():
                msg = self.consumer.poll(0.5)
                if msg is not None and msg.error():
                    log.warning("Kafka error: %s", msg.error())
                elif msg is not None:
                    first_at = first_at if self.pending else time.monotonic()
                    self.pending.append(msg)
                waited = time.monotonic() - first_at >= self.max_wait
                if self.pending and (len(self.pending) >= self.batch or waited):
                    self.write()
        finally:
            self.consumer.close()

    def assigned(self, _consumer, _partitions) -> None:
        """What was read before a rebalance and not confirmed is delivered again."""
        self.pending.clear()

    def write(self) -> None:
        rows: dict[str, list[tuple[bytes, bytes | None]]] = defaultdict(list)
        for msg in self.pending:
            raw = msg.value() or b""
            try:
                # One event per line, whatever white space the sender used.
                rows[TABLE_OF[msg.topic()]].append((json.dumps(json.loads(raw)).encode(), raw))
            except ValueError as exc:
                self._reject(raw, msg.key(), repr(exc))
        for table, batch in rows.items():
            self._store(table, batch)
        if self.running:
            self.consumer.commit(asynchronous=False)
            self.pending.clear()

    def _store(self, table: str, batch: list[tuple[bytes, bytes]]) -> None:
        try:
            self._patiently(lambda: self.store.insert(table, [line for line, _ in batch]))
            self.stored += len(batch)
        except httpx.HTTPStatusError as exc:
            if len(batch) == 1:
                self._reject(batch[0][1], None, exc.response.text[:300])
                return
            # Find the event ClickHouse does not like by halving the batch.
            middle = len(batch) // 2
            self._store(table, batch[:middle])
            self._store(table, batch[middle:])

    def _patiently(self, action: Callable[[], None]) -> None:
        """Wait while ClickHouse is down; an error in the data itself is raised at once."""
        while self.running:
            try:
                return action()
            except httpx.HTTPError as exc:
                refused = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 400
                if refused:
                    raise
                log.warning("ClickHouse is not answering, trying again: %r", exc)
                time.sleep(self.retry_after)

    def _reject(self, raw: bytes, key: bytes | None, why: str) -> None:
        log.warning("Event sent to the dead letters: %s", why)
        kafka.send_and_wait(self.dead_letters, DEAD_LETTERS, raw, key, error=why)
        self.rejected += 1

    def stop(self, *_args) -> None:
        self.running = False


def main() -> None:
    logs = setup_logging("corridor-analytics")
    worker = AnalyticsConsumer(
        kafka.consumer(os.getenv("KAFKA_GROUP_ID", "corridor-analytics")),
        ClickHouse.from_env(),
        kafka.producer(),
    )
    signal.signal(signal.SIGTERM, worker.stop)
    worker.run()
    if logs is not None:
        logs.shutdown()


if __name__ == "__main__":
    main()
