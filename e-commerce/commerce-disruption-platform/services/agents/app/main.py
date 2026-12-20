# Author: Animesh Kumar Dubey
"""Private FastAPI service for commerce disruption agent workflows."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from langgraph.checkpoint.postgres import PostgresSaver
from pydantic import BaseModel, ConfigDict, Field

from app import telemetry
from app.domain import DisruptionAnalysis, DisruptionRequest, SimulationRequest, SimulationResult
from app.graph import RuntimeServices, WorkflowLimits, analyze_disruption, create_graph
from app.providers import AIProviderError, OpenAIAdapter
from app.retrieval import KnowledgeRetriever
from app.risk import RiskFeatures, RiskScorer
from app.seed import seed_sample_knowledge
from app.simulation import simulate


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Initialize durable workflow persistence and external adapters once per process."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL must be configured")
    with PostgresSaver.from_conn_string(database_url) as checkpointer:
        checkpointer.setup()
        application.state.provider = OpenAIAdapter()
        application.state.retriever = KnowledgeRetriever.from_environment(
            application.state.provider
        )
        if os.getenv("SEED_SAMPLE_KNOWLEDGE", "").strip().lower() == "true":
            tenant_id = os.getenv("SEED_TENANT", "").strip() or "demo-retail"
            indexed = seed_sample_knowledge(application.state.retriever, tenant_id)
            logger.info("Seeded %d sample knowledge documents for tenant %s", indexed, tenant_id)
        services: RuntimeServices = {
            "model": application.state.provider,
            "retriever": application.state.retriever,
            "risk_model": risk_scorer,
        }
        limits = WorkflowLimits(max_model_calls=int(os.getenv("MAX_AGENT_CALLS", "24")))
        application.state.graph = create_graph(checkpointer, services, limits)
        yield


app = FastAPI(title="Commerce Disruption Agent Service", version="0.1.0", lifespan=lifespan)
logger = logging.getLogger("commerce.agents")
risk_scorer = RiskScorer()
TELEMETRY_ENABLED = telemetry.configure_telemetry(app)


def require_service_token(
    supplied_token: Annotated[str | None, Header(alias="X-Service-Token")] = None,
) -> None:
    """Protect private endpoints; production must inject this short-lived service credential."""
    expected_token = os.getenv("SERVICE_TOKEN", "").strip()
    if (
        not expected_token
        or not supplied_token
        or not hmac.compare_digest(supplied_token, expected_token)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "SERVICE_AUTH_FAILED"}
        )


@app.get("/health/live")
def liveness() -> dict[str, str]:
    """Liveness endpoint does not disclose dependency state or configuration."""
    return {"status": "ok"}


@app.get("/health/ready")
def readiness(request: Request) -> dict[str, str]:
    """Readiness is true only after workflow and retrieval adapters initialize."""
    if not hasattr(request.app.state, "graph") or not hasattr(request.app.state, "retriever"):
        raise HTTPException(status_code=503, detail={"code": "SERVICE_NOT_READY"})
    return {"status": "ready"}


class RiskScoreRequest(BaseModel):
    """Validated operational features; fields contain no direct customer identifiers."""

    model_config = ConfigDict(extra="forbid")

    inventory_coverage_hours: float = Field(ge=0, le=8760)
    supplier_delay_hours: float = Field(ge=0, le=10_000_000)
    carrier_delay_hours: float = Field(ge=0, le=10_000_000)
    warehouse_backlog_orders: int = Field(ge=0, le=10_000_000)
    daily_demand_units: int = Field(ge=0, le=10_000_000)


@app.post("/internal/v1/risk/score")
def score_risk(
    body: RiskScoreRequest,
    _: Annotated[None, Depends(require_service_token)],
) -> dict[str, object]:
    """Return baseline ML probability and reason codes; never authorize an action."""
    try:
        return risk_scorer.predict(RiskFeatures(**body.model_dump()))
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail={"code": "INVALID_RISK_FEATURES", "message": str(error)}
        ) from error


@app.post("/internal/v1/disruptions/analyze", response_model=DisruptionAnalysis)
def analyze(
    body: DisruptionRequest,
    request: Request,
    _: Annotated[None, Depends(require_service_token)],
) -> DisruptionAnalysis:
    """Run the recommendation-only graph; Java remains the user and policy boundary."""
    try:
        request_fingerprint = hashlib.sha256(
            f"{body.tenant_id}:{body.event_id}".encode()
        ).hexdigest()[:24]
        # Each investigation gets its own checkpoint thread. Reusing one thread per case would
        # replay the earlier run's accumulated findings and evidence into the new result.
        workflow_run_id = f"commerce-{request_fingerprint}-{uuid4().hex[:12]}"
        with telemetry.analysis_span(workflow_run_id) as span:
            result = analyze_disruption(request.app.state.graph, body, workflow_run_id)
            telemetry.record_analysis(span, result.status, result.model_calls)
        return result
    except AIProviderError as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "AI_PROVIDER_UNAVAILABLE", "message": str(error), "retryable": True},
        ) from error
    except (TimeoutError, ConnectionError) as error:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "DEPENDENCY_UNAVAILABLE",
                "message": "Analysis dependency is unavailable",
                "retryable": True,
            },
        ) from error
    except Exception as error:
        # Avoid returning provider, prompt, request, and credential details to callers.
        correlation_id = str(uuid4())
        logger.exception("Agent workflow failed; correlation_id=%s", correlation_id)
        raise HTTPException(
            status_code=500,
            detail={
                "code": "ANALYSIS_FAILED",
                "correlation_id": correlation_id,
                "retryable": False,
            },
        ) from error


@app.post("/internal/v1/simulations", response_model=SimulationResult)
def run_simulation(
    body: SimulationRequest,
    _: Annotated[None, Depends(require_service_token)],
) -> SimulationResult:
    """Deterministic what-if against the synthetic twin; it never touches live systems."""
    return simulate(body, body.action_type)


class KnowledgeDocument(BaseModel):
    """One bounded source chunk for an authorized ingestion adapter."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100)
    source_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=12_000)


@app.post("/internal/v1/knowledge/documents", status_code=201)
def ingest_knowledge(
    body: KnowledgeDocument,
    request: Request,
    _: Annotated[None, Depends(require_service_token)],
) -> dict[str, str]:
    """Index a source chunk; Java must verify tenant and source ownership first."""
    try:
        chunk_id = request.app.state.retriever.ingest(
            body.tenant_id, body.source_id, body.title, body.category, body.text
        )
        return {"status": "indexed", "chunk_id": chunk_id}
    except AIProviderError as error:
        raise HTTPException(
            status_code=503, detail={"code": "EMBEDDING_PROVIDER_UNAVAILABLE"}
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail={"code": "INVALID_KNOWLEDGE_DOCUMENT", "message": str(error)}
        ) from error
    except Exception as error:
        raise HTTPException(
            status_code=503, detail={"code": "KNOWLEDGE_INDEX_UNAVAILABLE"}
        ) from error
