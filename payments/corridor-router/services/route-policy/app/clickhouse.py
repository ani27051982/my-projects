# Author: Animesh Kumar Dubey
"""A small ClickHouse client over its HTTP interface, and the analytics tables."""

from __future__ import annotations

import json
import os

import httpx

# Events can arrive twice. ReplacingMergeTree keeps one row per event, and FINAL makes a query
# count each event once even before the background merge has run.
TABLES = {
    "attempts": """
        CREATE TABLE IF NOT EXISTS attempts (
            eventId UUID, payoutId UUID, attemptNo UInt8, corridor LowCardinality(String),
            routeId LowCardinality(String), partner LowCardinality(String), success Bool,
            status LowCardinality(String), latencyMs UInt32, isoReason Nullable(String),
            amount Decimal(18, 2), feeAmount Decimal(18, 2), occurredAt DateTime64(3, 'UTC')
        ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(occurredAt)
        ORDER BY (corridor, occurredAt, eventId)""",
    "payouts": """
        CREATE TABLE IF NOT EXISTS payouts (
            eventId UUID, payoutId UUID, merchantId String, corridor LowCardinality(String),
            status LowCardinality(String), failureReason Nullable(String),
            amount Decimal(18, 2), occurredAt DateTime64(3, 'UTC')
        ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(occurredAt)
        ORDER BY (corridor, occurredAt, eventId)""",
    "fx_observations": """
        CREATE TABLE IF NOT EXISTS fx_observations (
            eventId UUID, corridor LowCardinality(String), routeId LowCardinality(String),
            partner LowCardinality(String), rail LowCardinality(String), amount Float64,
            hour UInt8, weekday Bool, midRate Float64, quotedRate Float64, spreadBps Float64,
            occurredAt DateTime64(3, 'UTC')
        ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(occurredAt)
        ORDER BY (corridor, occurredAt, eventId)""",
}


class ClickHouse:
    def __init__(
        self,
        url: str,
        user: str = "default",
        password: str = "",
        database: str = "corridor",
        client: httpx.Client | None = None,
    ) -> None:
        self.url = url
        self.database = database
        headers = {"X-ClickHouse-User": user, "X-ClickHouse-Key": password}
        self.client = client or httpx.Client(timeout=30.0)
        self.client.headers.update(headers)

    @classmethod
    def from_env(cls) -> ClickHouse:
        return cls(
            os.getenv("CLICKHOUSE_URL", "http://clickhouse:8123"),
            os.getenv("CLICKHOUSE_USER", "default"),
            os.getenv("CLICKHOUSE_PASSWORD", ""),
            os.getenv("CLICKHOUSE_DATABASE", "corridor"),
        )

    def _post(self, query: str, body: bytes = b"", database: str | None = None, **settings):
        params = {"query": query, "database": database or self.database, **settings}
        resp = self.client.post(self.url, params=params, content=body)
        resp.raise_for_status()
        return resp

    def create_tables(self) -> None:
        self._post(f"CREATE DATABASE IF NOT EXISTS {self.database}", database="default")
        for ddl in TABLES.values():
            self._post(ddl)

    def insert(self, table: str, rows: list[bytes]) -> None:
        """Insert events as they came from Kafka; fields the table does not have are skipped."""
        self._post(
            f"INSERT INTO {table} FORMAT JSONEachRow",
            b"\n".join(rows),
            input_format_skip_unknown_fields=1,
            input_format_null_as_default=0,
            date_time_input_format="best_effort",
        )

    def rows(self, query: str, **params) -> list[dict]:
        """Query with {name:Type} placeholders, which ClickHouse fills in safely itself."""
        text = self._post(
            query + " FORMAT JSONEachRow",
            output_format_json_quote_64bit_integers=0,
            **{f"param_{k}": v for k, v in params.items()},
        ).text
        return [json.loads(line) for line in text.splitlines()]

    def parquet(self, query: str, **params) -> bytes:
        return self._post(
            query + " FORMAT Parquet", **{f"param_{k}": v for k, v in params.items()}
        ).content
