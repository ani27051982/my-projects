# Author: Animesh Kumar Dubey
"""Validated domain contracts shared by HTTP handlers and agent nodes."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RecoveryAction = Literal["reroute_inventory", "split_shipment", "substitute_sku", "hold_for_review"]


class OperationalSignal(BaseModel):
    """A sanitized, timestamped signal from an upstream commerce system."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["order", "inventory", "warehouse", "carrier", "supplier"]
    entity_id: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=2_000)
    observed_at: str = Field(min_length=10, max_length=40)
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict, max_length=30)


class DisruptionRequest(BaseModel):
    """An analysis request; tenant identity is injected by the trusted Java API."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100)
    event_id: str = Field(min_length=1, max_length=120)
    disruption_type: Literal[
        "supplier_delay", "carrier_outage", "warehouse_backlog", "inventory_shortage"
    ]
    summary: str = Field(min_length=1, max_length=4_000)
    affected_skus: list[str] = Field(min_length=1, max_length=100)
    region: str = Field(min_length=1, max_length=100)
    signals: list[OperationalSignal] = Field(min_length=1, max_length=200)


class RetrievedEvidence(BaseModel):
    """A source fragment returned by the tenant-filtered retriever."""

    chunk_id: str
    source_id: str
    title: str
    excerpt: str
    score: float = Field(ge=0.0, le=1.0)


class AgentFinding(BaseModel):
    """Structured specialist output; citations must reference retrieved chunk IDs."""

    agent: Literal["inventory", "fulfillment", "customer_impact"]
    status: Literal["supported", "insufficient_evidence"]
    summary: str = Field(min_length=1, max_length=2_000)
    confidence: float = Field(ge=0.0, le=1.0)
    reason_codes: list[str] = Field(default_factory=list, max_length=20)
    cited_chunk_ids: list[str] = Field(default_factory=list, max_length=20)
    warnings: list[str] = Field(default_factory=list, max_length=20)


class SimulationRequest(BaseModel):
    """A what-if request for one recovery action against the synthetic digital twin."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=100)
    event_id: str = Field(min_length=1, max_length=120)
    affected_skus: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        min_length=1, max_length=100
    )
    region: str = Field(min_length=1, max_length=100)
    action_type: RecoveryAction


class SimulationResult(BaseModel):
    """Deterministic what-if outcome computed from synthetic inputs, never live systems."""

    action_type: RecoveryAction
    orders_at_risk: int = Field(ge=0)
    orders_protected: int = Field(ge=0)
    expected_delay_hours_before: float = Field(ge=0.0)
    expected_delay_hours_after: float = Field(ge=0.0)
    estimated_cost: float = Field(ge=0.0)
    assumptions: list[str] = Field(default_factory=list, max_length=300)
    synthetic: Literal[True] = True

    @model_validator(mode="after")
    def _protected_within_risk(self) -> SimulationResult:
        if self.orders_protected > self.orders_at_risk:
            raise ValueError("orders_protected cannot exceed orders_at_risk")
        return self


class RecoveryOption(BaseModel):
    """A recommendation for simulation and human review, never direct execution."""

    action_type: RecoveryAction
    rationale: str = Field(min_length=1, max_length=2_000)
    expected_benefit: str = Field(min_length=1, max_length=500)
    estimated_cost: str = Field(min_length=1, max_length=300)
    cited_chunk_ids: list[str] = Field(default_factory=list, max_length=20)
    approval_required: Literal[True] = True
    simulation: SimulationResult | None = Field(
        default=None, description="Set by the service's deterministic simulator, never by a model."
    )


AgentName = Literal["inventory", "fulfillment", "customer_impact"]
Participant = Literal[
    "supervisor", "inventory", "fulfillment", "customer_impact", "reviewer", "system"
]


class AgentMessage(BaseModel):
    """One entry on the shared board the agents use to talk to each other."""

    id: str = Field(min_length=1, max_length=80)
    round: int = Field(ge=0, le=20)
    sender: Participant
    recipient: str = Field(min_length=1, max_length=40)
    kind: Literal["plan", "finding", "question", "answer", "tool", "review", "revision", "notice"]
    content: str = Field(min_length=1, max_length=2_000)
    in_reply_to: str | None = None
    cited_chunk_ids: list[str] = Field(default_factory=list, max_length=20)


class ToolRun(BaseModel):
    """One model tool call with its exact inputs, so that the models can learn from outcomes."""

    agent: AgentName
    tool: Literal["risk_score", "forecast"]
    features: dict[str, float]
    result: dict[str, Any]


class DisruptionAnalysis(BaseModel):
    """Public result returned to the Java case API."""

    event_id: str
    workflow_run_id: str
    status: Literal["recommendations_ready", "insufficient_evidence"]
    risk_band: Literal["low", "medium", "high", "unknown"]
    findings: list[AgentFinding]
    evidence: list[RetrievedEvidence]
    recommendations: list[RecoveryOption]
    conversation: list[AgentMessage] = Field(default_factory=list)
    tool_runs: list[ToolRun] = Field(default_factory=list)
    model_calls: int = Field(default=0, ge=0)
    approval_required: Literal[True] = True
