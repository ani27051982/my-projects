# Author: Animesh Kumar Dubey
"""Private HTTP service of the agents: event triage, scoring, simulation and knowledge.

Investigations do not come through here. They are jobs on Kafka, run by investigation_worker.py.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app import telemetry
from app.anomaly import AnomalyDetector
from app.domain import SimulationRequest, SimulationResult
from app.forecast import Forecaster, ForecastFeatures
from app.providers import AIProviderError, build_embedder, wait_until_ready
from app.retrieval import KnowledgeRetriever
from app.risk import RiskFeatures, RiskModelUnavailableError, RiskScorer
from app.security import ServiceAuth
from app.seed import seed_sample_knowledge
from app.simulation import simulate
from app.triage import KeywordTriage, build_triage


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Connect to the search index and load the models before the first request."""
    embedder = build_embedder()
    retriever = KnowledgeRetriever.from_environment(embedder)
    if os.getenv("SEED_SAMPLE_KNOWLEDGE", "").strip().lower() == "true":
        tenant_id = os.getenv("SEED_TENANT", "").strip() or "demo-retail"
        if not wait_until_ready(embedder):
            logger.warning("The embedding model does not answer; samples will be missing")
        indexed = seed_sample_knowledge(retriever, tenant_id)
        logger.info("Seeded %d sample knowledge documents for tenant %s", indexed, tenant_id)
    forecaster.warm_up()
    event_triage.warm_up()
    application.state.retriever = retriever
    yield
    del application.state.retriever
    telemetry.shut_down()


app = FastAPI(title="Commerce Disruption Agent Service", version="0.2.0", lifespan=lifespan)
logger = logging.getLogger("commerce.agents")
risk_scorer = RiskScorer.from_environment()
forecaster = Forecaster.from_environment()
event_triage = build_triage()
anomaly_detector = AnomalyDetector()
fallback_triage = KeywordTriage()
service_auth = ServiceAuth.from_environment()
telemetry.configure_telemetry("commerce-agent-service", app)


@app.get("/health/live")
def liveness() -> dict[str, str]:
    """Liveness endpoint does not disclose dependency state or configuration."""
    return {"status": "ok"}


@app.get("/health/ready")
def readiness(request: Request) -> dict[str, str]:
    """Ready once the search index is reachable and the models are loaded."""
    if not hasattr(request.app.state, "retriever"):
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
    _: Annotated[None, Depends(service_auth)],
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
    _: Annotated[None, Depends(service_auth)],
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
    _: Annotated[None, Depends(service_auth)],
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


@app.post("/internal/v1/simulations", response_model=SimulationResult)
def run_simulation(
    body: SimulationRequest,
    _: Annotated[None, Depends(service_auth)],
) -> SimulationResult:
    """Deterministic what-if against the synthetic twin; it never touches live systems."""
    return simulate(body, body.action_type)


class KnowledgeDocument(BaseModel):
    """One document from an authorized ingestion adapter; long text is indexed in pieces."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100)
    source_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=12_000)
    version: int = Field(ge=1)


@app.post("/internal/v1/knowledge/documents", status_code=201)
def ingest_knowledge(
    body: KnowledgeDocument,
    request: Request,
    _: Annotated[None, Depends(service_auth)],
) -> dict[str, str]:
    """Index a new version without using it in searches yet; Java decides when to switch."""
    try:
        chunk_id = request.app.state.retriever.ingest(
            body.tenant_id,
            body.source_id,
            body.title,
            body.category,
            body.text,
            version=body.version,
            active=False,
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


class KnowledgeVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100)
    source_id: str = Field(min_length=1, max_length=200)
    version: int = Field(ge=1)


@app.post("/internal/v1/knowledge/activate")
def activate_knowledge(
    body: KnowledgeVersion,
    request: Request,
    _: Annotated[None, Depends(service_auth)],
) -> dict[str, str]:
    """Search this version from now on, then remove the older ones. Safe to repeat."""
    try:
        request.app.state.retriever.activate(body.tenant_id, body.source_id, body.version)
        return {"status": "active"}
    except LookupError as error:
        raise HTTPException(status_code=422, detail={"code": "VERSION_NOT_INDEXED"}) from error
    except Exception as error:
        raise HTTPException(
            status_code=503, detail={"code": "KNOWLEDGE_INDEX_UNAVAILABLE"}
        ) from error


@app.post("/internal/v1/knowledge/remove")
def remove_knowledge(
    body: KnowledgeVersion,
    request: Request,
    _: Annotated[None, Depends(service_auth)],
) -> dict[str, str]:
    """Take a version that could not be finished out of the index. Safe to repeat."""
    try:
        request.app.state.retriever.remove(body.tenant_id, body.source_id, body.version)
        return {"status": "removed"}
    except Exception as error:
        raise HTTPException(
            status_code=503, detail={"code": "KNOWLEDGE_INDEX_UNAVAILABLE"}
        ) from error
