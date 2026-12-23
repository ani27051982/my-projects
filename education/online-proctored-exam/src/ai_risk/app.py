"""HTTP API of the AI risk service, internal use only. Author: Animesh Kumar Dubey."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from ai_risk import metrics, telemetry
from ai_risk.config import Settings
from ai_risk.consumer import SignalRequest, SignalWorker, count_signal
from ai_risk.model import build_signal, load_model, model_info
from ai_risk.policy_retrieval import build_library


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Without settings they are read from the environment at start-up."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = settings or Settings.from_env()
        app.state.model = load_model(config.model_path)
        app.state.policies = await asyncio.to_thread(
            build_library, config.policy_dir, config.qdrant_url, config.embedding_model
        )
        worker = SignalWorker(config, app.state.model) if config.consumer_enabled else None
        app.state.worker = worker
        task = asyncio.create_task(worker.run()) if worker else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            telemetry.shut_down()

    app = FastAPI(title="Exam risk signal service", version="0.3.0", lifespan=lifespan)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "UP"}

    @app.get("/health/ready")
    def ready(response: Response) -> dict[str, str]:
        worker = app.state.worker
        if worker is None:
            return {"status": "UP", "worker": "disabled", "model": app.state.model.kind}
        if not worker.running:
            response.status_code = 503
        return {
            "status": "UP" if worker.running else "DOWN",
            "worker": "running" if worker.running else "not running",
            "model": app.state.model.kind,
        }

    @app.get("/metrics")
    def prometheus() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/v1/model")
    def model() -> dict[str, Any]:
        return model_info(app.state.model)

    @app.post("/v1/signals")
    def signal(body: SignalRequest) -> dict[str, Any]:
        started = time.perf_counter()
        result = build_signal(app.state.model, body.attempt_id, body.active_signals, body.session)
        metrics.SCORING_SECONDS.observe(time.perf_counter() - started)
        count_signal(result, "http")
        return result

    @app.get("/v1/policies/search")
    def search_policies(
        tenant_id: Annotated[str, Query(min_length=1, max_length=200)],
        q: Annotated[str, Query(min_length=1, max_length=500)],
        limit: Annotated[int, Query(ge=1, le=20)] = 5,
    ) -> dict[str, Any]:
        try:
            passages = app.state.policies.search(tenant_id, q, limit)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {"passages": [asdict(passage) for passage in passages]}

    telemetry.configure(app)
    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per Qdrant call otherwise
app = create_app()
