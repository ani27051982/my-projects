# Author: Animesh Kumar Dubey
"""Runs investigations as background jobs: requests from Kafka in, progress and results out.

What it does when something goes wrong:

- The worker stops in the middle: Kafka delivers the request again, and the run continues after its
  last finished agent step, because every step is checkpointed in PostgreSQL. Finished steps are
  not paid for twice.
- Two workers get the same request, for example while Kafka moves partitions: a PostgreSQL lock
  on the investigation lets only one of them run it. The other one waits, then finds it finished.
- Kafka is away: the result waits, and the request is confirmed only when the result was sent.
- A request that cannot be read goes to the dead-letter topic at once. When it names its
  investigation, that one fails at once too, so that nobody waits for it.
- A failing agent step leaves a gap (see graph.py). When the whole run fails, the result says why.

Run with:  python -m app.investigation_worker
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Literal

import psycopg
from confluent_kafka import TopicPartition
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import NodeTimeoutError
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from app import kafka, telemetry
from app.budget import TokenBudget, TokenBudgetExceededError
from app.domain import DisruptionRequest
from app.failover import FailoverModel, ModelRoute
from app.forecast import Forecaster
from app.graph import RuntimeServices, WorkflowLimits, create_graph, run_steps, to_analysis
from app.providers import AIProviderError, build_embedder, build_language_model
from app.retrieval import KnowledgeRetriever
from app.risk import RiskScorer

log = logging.getLogger("commerce.agents.worker")

REQUESTS = "commerce.investigation-requests"
PROGRESS = "commerce.investigation-progress"
RESULTS = "commerce.investigation-results"
DEAD_LETTERS = REQUESTS + ".dlt"
GROUP = "commerce-investigators"
SEND_AGAIN_SECONDS = 2.0


class _Message(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    schema_version: Literal[1] = 1
    investigation_id: str = Field(min_length=1, max_length=80)

    def encoded(self) -> bytes:
        return self.model_dump_json(by_alias=True).encode()


class _Named(BaseModel):
    """The one field of a request that says whose it is, whatever else is wrong with it."""

    investigation_id: str = Field(alias="investigationId", min_length=1, max_length=80)


class InvestigationRequest(_Message):
    tenant_id: str = Field(min_length=1, max_length=100)
    deadline: datetime
    request: DisruptionRequest


class Progress(_Message):
    seq: int = Field(ge=1)
    agent: str
    kind: str
    text: str


class Result(_Message):
    status: Literal["DONE", "INSUFFICIENT", "FAILED"]
    analysis: dict[str, Any] | None = None
    model_calls: int = 0
    error_code: str | None = None


class Offsets:
    """Which requests of a partition are finished; only a gapless run of them may be confirmed."""

    def __init__(self) -> None:
        self._open: dict[tuple[str, int], dict[int, bool]] = defaultdict(dict)

    def started(self, message: kafka.Message) -> None:
        self._open[message.topic(), message.partition()][message.offset()] = False

    def finished(self, message: kafka.Message) -> int | None:
        """The next offset to read after a restart, or None while an earlier one still runs."""
        partition = self._open[message.topic(), message.partition()]
        if message.offset() not in partition:
            return None  # The partition was given away meanwhile.
        partition[message.offset()] = True
        confirmed = None
        for offset in sorted(partition):
            if not partition[offset]:
                break
            del partition[offset]
            confirmed = offset + 1
        return confirmed

    def forget(self, partitions: list[TopicPartition]) -> None:
        for item in partitions:
            self._open.pop((item.topic, item.partition), None)


@asynccontextmanager
async def postgres_lock(database_url: str, name: str) -> AsyncIterator[None]:
    """Hold a lock with this name; PostgreSQL frees it when the connection ends for any reason."""
    async with await psycopg.AsyncConnection.connect(
        database_url, autocommit=True, keepalives_idle=10, keepalives_interval=5, keepalives_count=3
    ) as connection:
        await connection.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (name,))
        yield


class InvestigationWorker:
    def __init__(
        self,
        consumer: kafka.Consumer,
        producer: kafka.Producer,
        graph: Any,
        lock: Callable[[str], Any],
        *,
        at_once: int = 2,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.consumer = consumer
        self.producer = producer
        self.graph = graph
        self.lock = lock
        self.at_once = at_once
        self.now = now
        self.offsets = Offsets()
        self.jobs: set[asyncio.Task] = set()
        self.stopping = asyncio.Event()

    # Reading ----------------------------------------------------------------------------------

    async def run(self) -> None:
        """Take requests until ``stopping`` is set. Unfinished ones are read again by the next."""
        self.consumer.subscribe([REQUESTS], on_assign=self._assigned, on_revoke=self._revoked)
        paused = False
        try:
            while not self.stopping.is_set():
                full = len(self.jobs) >= self.at_once
                if full != paused:
                    # Polling goes on while all places are taken, or Kafka would drop this worker.
                    (self.consumer.pause if full else self.consumer.resume)(
                        self.consumer.assignment()
                    )
                    paused = full
                message = await asyncio.to_thread(self.consumer.poll, 0.2)
                if message is None:
                    continue
                if message.error():
                    log.warning("Kafka error: %s", message.error())
                    continue
                self.offsets.started(message)
                job = asyncio.create_task(self._handle(message))
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
        finally:
            for job in self.jobs:
                job.cancel()
            await asyncio.gather(*self.jobs, return_exceptions=True)
            self.consumer.close()

    def _assigned(self, _consumer: Any, partitions: list[TopicPartition]) -> None:
        log.info("Now reading %d partitions", len(partitions))
        if len(self.jobs) >= self.at_once:
            self.consumer.pause(partitions)

    def _revoked(self, _consumer: Any, partitions: list[TopicPartition]) -> None:
        self.offsets.forget(partitions)

    async def _handle(self, message: kafka.Message) -> None:
        body = message.value() or b""
        try:
            job = InvestigationRequest.model_validate_json(body)
            if job.request.tenant_id != job.tenant_id:
                raise ValueError("The request names another tenant")
        except ValueError as error:
            problem = (
                f"{error.error_count()} fields" if isinstance(error, ValidationError) else error
            )
            log.warning("Request sent to the dead letters: %s", problem)
            await self._send(DEAD_LETTERS, body, message.key())
            if refused := _refusal(body):
                telemetry.record_investigation(refused.status, 0, 0.0)
                await self._send(RESULTS, refused.encoded(), message.key())
        else:
            carrier = {key: value.decode() for key, value in message.headers() or []}
            with telemetry.investigation_span(job.investigation_id, carrier):
                await self._send(RESULTS, (await self._investigate(job)).encoded(), message.key())
        confirmed = self.offsets.finished(message)
        if confirmed is not None:
            offset = TopicPartition(message.topic(), message.partition(), confirmed)
            await asyncio.to_thread(self.consumer.commit, offsets=[offset], asynchronous=False)

    async def _send(self, topic: str, value: bytes, key: bytes | None) -> None:
        while True:
            try:
                return await asyncio.to_thread(
                    kafka.send_and_wait, self.producer, topic, value, key
                )
            except (kafka.DeliveryError, BufferError) as error:
                log.warning("Sending again in %.0f s: %s", SEND_AGAIN_SECONDS, error)
                await asyncio.sleep(SEND_AGAIN_SECONDS)

    # Working ----------------------------------------------------------------------------------

    async def _investigate(self, job: InvestigationRequest) -> Result:
        started = time.monotonic()
        state: dict[str, Any] = {}
        left = (job.deadline - self.now()).total_seconds()
        try:
            async with asyncio.timeout(max(left, 0)), self.lock(job.investigation_id):
                await self._progress(job, 1, "system", "notice", "An agent team took the case.")
                sent = 0
                async for state in run_steps(self.graph, job.request, job.investigation_id):
                    for position, item in enumerate(state.get("messages", [])[sent:], start=sent):
                        # The number of a step is its place on the board, so it never changes.
                        await self._progress(
                            job, position + 2, item["sender"], item["kind"], item["content"]
                        )
                        sent = position + 1
            analysis = to_analysis(state)
            result = Result(
                investigation_id=job.investigation_id,
                status="DONE" if analysis.recommendations else "INSUFFICIENT",
                analysis=analysis.model_dump(mode="json"),
                model_calls=analysis.model_calls,
            )
        except Exception as error:
            code = _error_code(error)
            log.warning(
                "Investigation %s failed: %s",
                job.investigation_id,
                code,
                exc_info=error if code == "ANALYSIS_FAILED" else None,
            )
            result = Result(
                investigation_id=job.investigation_id,
                status="FAILED",
                error_code=code,
                model_calls=state.get("model_calls", 0),
            )
        took = time.monotonic() - started
        telemetry.record_investigation(result.status, result.model_calls, took)
        log.info(
            "Investigation %s ended after %.1f s and %d model calls: %s",
            job.investigation_id,
            took,
            result.model_calls,
            result.status,
        )
        return result

    async def _progress(
        self, job: InvestigationRequest, seq: int, agent: str, kind: str, text: str
    ) -> None:
        """Best effort: the analyst misses a line when Kafka is away, and the run goes on."""
        step = Progress(
            investigation_id=job.investigation_id, seq=seq, agent=agent, kind=kind, text=text
        )
        key = job.investigation_id.encode()
        try:
            await asyncio.to_thread(
                kafka.send_and_wait, self.producer, PROGRESS, step.encoded(), key
            )
        except (kafka.DeliveryError, BufferError) as error:
            log.warning("Progress not shown: %s", error)


def _refusal(body: bytes) -> Result | None:
    """The result of a request that can never run, or None when nobody can tell whose it is."""
    try:
        investigation_id = _Named.model_validate_json(body).investigation_id
    except ValidationError:
        return None
    return Result(investigation_id=investigation_id, status="FAILED", error_code="INVALID_REQUEST")


def _error_code(error: Exception) -> str:
    """What the analyst may know. Details stay in the log of this service."""
    if isinstance(error, TokenBudgetExceededError):
        return "TOKEN_BUDGET_USED_UP"
    if isinstance(error, AIProviderError):
        return "MODEL_UNAVAILABLE"
    if isinstance(error, NodeTimeoutError):
        return "STEP_TIMED_OUT"
    if isinstance(error, TimeoutError):
        return "TIMED_OUT"
    return "ANALYSIS_FAILED"


def build_model(budget: TokenBudget) -> FailoverModel:
    """The model in LLM_MODEL, and the one in LLM_BACKUP_MODEL when it is set."""

    def spend(tokens: int) -> None:
        budget.spend(tokens)
        telemetry.model_tokens_total.add(tokens)

    backup = os.getenv("LLM_BACKUP_MODEL", "").strip()
    # With a second model there is no point in asking the first one twice.
    retries = 0 if backup else 1
    routes = [ModelRoute("primary", build_language_model(retries=retries, on_usage=spend))]
    if backup:
        model = build_language_model(
            os.getenv("LLM_BACKUP_PROVIDER", "").strip() or None,
            model=backup,
            retries=0,
            on_usage=spend,
        )
        routes.append(ModelRoute("backup", model))
    return FailoverModel(routes, budget)


async def serve(stopping: asyncio.Event | None = None) -> None:
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL must be configured")
    at_once = int(os.getenv("INVESTIGATIONS_AT_ONCE", "2"))
    services: RuntimeServices = {
        "model": build_model(TokenBudget.from_environment()),
        "retriever": KnowledgeRetriever.from_environment(build_embedder()),
        "risk_model": RiskScorer.from_environment(),
        "forecaster": Forecaster.from_environment(),
    }
    services["forecaster"].warm_up()
    limits = WorkflowLimits(
        max_model_calls=int(os.getenv("MAX_AGENT_CALLS", "24")),
        step_seconds=float(os.getenv("AGENT_STEP_SECONDS", "60")),
    )
    async with AsyncConnectionPool(
        database_url,
        min_size=1,
        max_size=at_once + 2,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        # A connection that broke while the database was away is replaced before use.
        check=AsyncConnectionPool.check_connection,
    ) as pool:
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        worker = InvestigationWorker(
            kafka.consumer(os.getenv("KAFKA_GROUP_ID", GROUP)),
            kafka.producer(),
            create_graph(checkpointer, services, limits),
            lambda name: postgres_lock(database_url, name),
            at_once=at_once,
        )
        worker.stopping = stopping or worker.stopping
        for name in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(name, worker.stopping.set)
        await worker.run()


def main() -> None:
    telemetry.configure_telemetry("commerce-investigation-worker")
    try:
        asyncio.run(serve())
    finally:
        telemetry.shut_down()


if __name__ == "__main__":
    main()
