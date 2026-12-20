# Author: Animesh Kumar Dubey
"""Private FastAPI service for commerce disruption agent workflows."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from langgraph.checkpoint.postgres import PostgresSaver
from pydantic import BaseModel, ConfigDict, Field

from app import telemetry
from app.anomaly import AnomalyDetector
from app.domain import DisruptionAnalysis, DisruptionRequest, SimulationRequest, SimulationResult
from app.forecast import Forecaster, ForecastFeatures
from app.graph import RuntimeServices, WorkflowLimits, analyze_disruption, create_graph
from app.providers import AIProviderError, build_embedder, build_language_model
from app.retrieval import KnowledgeRetriever
from app.risk import RiskFeatures, RiskModelUnavailableError, RiskScorer
from app.seed import seed_sample_knowledge
from app.simulation import simulate
from app.triage import KeywordTriage, build_triage


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Initialize durable workflow persistence and external adapters once per process."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL must be configured")
    with PostgresSaver.from_conn_string(database_url) as checkpointer:
        checkpointer.setup()
        # Chat model and embedder are built independently: LLM_PROVIDER=vllm with
        # EMBEDDING_PROVIDER=huggingface needs no OpenAI key at all.
        application.state.provider = build_language_model()
        application.state.embedder = build_embedder()
        application.state.retriever = KnowledgeRetriever.from_environment(
            application.state.embedder
        )
        if os.getenv("SEED_SAMPLE_KNOWLEDGE", "").strip().lower() == "true":
            tenant_id = os.getenv("SEED_TENANT", "").strip() or "demo-retail"
            indexed = seed_sample_knowledge(application.state.retriever, tenant_id)
            logger.info("Seeded %d sample knowledge documents for tenant %s", indexed, tenant_id)
        services: RuntimeServices = {
            "model": application.state.provider,
            "retriever": application.state.retriever,
            "risk_model": risk_scorer,
            "forecaster": forecaster,
        }
        # Load or train models now so the first request after startup is not slow.
        forecaster.warm_up()
        event_triage.warm_up()
        limits = WorkflowLimits(max_model_calls=int(os.getenv("MAX_AGENT_CALLS", "24")))
        application.state.graph = create_graph(checkpointer, services, limits)
        yield


app = FastAPI(title="Commerce Disruption Agent Service", version="0.1.0", lifespan=lifespan)
logger = logging.getLogger("commerce.agents")
risk_scorer = RiskScorer.from_environment()
forecaster = Forecaster()
event_triage = build_triage()
anomaly_detector = AnomalyDetector()
fallback_triage = KeywordTriage()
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
    except RiskModelUnavailableError as error:
        raise HTTPException(
            status_code=503, detail={"code": "RISK_MODEL_UNAVAILABLE", "retryable": True}
        ) from error


class ForecastRequest(BaseModel):
    """Bounded operational features for one SKU at one site; no customer identifiers."""

    model_config = ConfigDict(extra="forbid")

    on_hand_units: int = Field(ge=0, le=10_000_000)
    daily_demand_units: int = Field(ge=0, le=10_000_000)
    inbound_units: int = Field(default=0, ge=0, le=10_000_000)
    inbound_eta_hours: float = Field(default=0.0, ge=0, le=8760)
    supplier_delay_hours: float = Field(default=0.0, ge=0, le=8760)
    carrier_delay_hours: float = Field(default=0.0, ge=0, le=8760)
    warehouse_backlog_orders: int = Field(default=0, ge=0, le=10_000_000)
    warehouse_daily_capacity_orders: int = Field(default=1_000, ge=0, le=10_000_000)


@app.post("/internal/v1/forecasts")
def forecast_stockout_and_delay(
    body: ForecastRequest,
    _: Annotated[None, Depends(require_service_token)],
) -> dict[str, object]:
    """P10/P50/P90 hours until stockout and delivery delay; advisory, synthetic baseline."""
    try:
        return forecaster.predict(ForecastFeatures(**body.model_dump()))
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail={"code": "INVALID_FORECAST_FEATURES", "message": str(error)}
        ) from error


class EventAssessmentRequest(BaseModel):
    """One operational event as accepted by the Java intake; tenant comes from the event."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100)
    event_id: str = Field(min_length=1, max_length=120)
    source: Literal["order", "inventory", "warehouse", "carrier", "supplier"]
    disruption_type: Literal[
        "supplier_delay", "carrier_outage", "warehouse_backlog", "inventory_shortage"
    ]
    entity_id: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=4_000)
    occurred_at: datetime


class TriageAssessment(BaseModel):
    urgency: Literal["urgent", "routine", "informational"]
    urgency_score: float = Field(ge=0.0, le=1.0)
    category: Literal[
        "supplier_delay", "carrier_outage", "warehouse_backlog", "inventory_shortage", "other"
    ]
    category_score: float = Field(ge=0.0, le=1.0)
    category_matches_declared: bool
    provider: str
    model: str


class AnomalyAssessment(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    is_anomaly: bool
    model: str


class EventAssessment(BaseModel):
    triage: TriageAssessment
    anomaly: AnomalyAssessment


@app.post("/internal/v1/events/assess", response_model=EventAssessment)
def assess_event(
    body: EventAssessmentRequest,
    _: Annotated[None, Depends(require_service_token)],
) -> EventAssessment:
    """Triage and anomaly hints for intake; advisory only and safe to call best effort."""
    try:
        try:
            triage = TriageAssessment(**event_triage.classify(body.summary, body.disruption_type))
        except Exception:  # A misbehaving classifier must not block intake.
            logger.warning("Triage provider failed; using keyword rules")
            triage = TriageAssessment(
                **fallback_triage.classify(body.summary, body.disruption_type)
            )
        anomaly = AnomalyAssessment(
            **anomaly_detector.assess(
                body.tenant_id,
                body.event_id,
                body.source,
                body.disruption_type,
                body.entity_id,
                body.summary,
                body.occurred_at,
            )
        )
        return EventAssessment(triage=triage, anomaly=anomaly)
    except Exception as error:
        correlation_id = str(uuid4())
        logger.exception("Event assessment failed; correlation_id=%s", correlation_id)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "EVENT_ASSESSMENT_UNAVAILABLE",
                "correlation_id": correlation_id,
                "retryable": True,
            },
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
