# Author: Animesh Kumar Dubey
"""Unit tests for hierarchical routing, evidence checks, and approval boundaries."""

from __future__ import annotations

import re

from langgraph.checkpoint.memory import InMemorySaver

from app.domain import AgentFinding, DisruptionRequest, RecoveryOption, RetrievedEvidence
from app.graph import analyze_disruption, create_graph


class FakeRetriever:
    def __init__(self, *, return_evidence: bool = True) -> None:
        self.return_evidence = return_evidence
        self.queries: list[tuple[str, list[str]]] = []

    def retrieve(self, tenant_id: str, query: str, categories: list[str], limit: int = 5):
        self.queries.append((tenant_id, categories))
        if not self.return_evidence:
            return []
        return [
            RetrievedEvidence(
                chunk_id="chunk-1",
                source_id="playbook-1",
                title="Inventory and delivery recovery playbook",
                excerpt="Reroute available stock after checking regional limits.",
                score=0.91,
            )
        ]


class FakeModel:
    def __init__(self, *, invalid_citation: bool = False) -> None:
        self.invalid_citation = invalid_citation
        self.agent_calls: list[str] = []

    def generate(self, system_prompt, user_prompt, response_type):
        if response_type is AgentFinding:
            match = re.search(r"Specialist role: ([a-z_]+);", user_prompt)
            agent = match.group(1) if match else "inventory"
            self.agent_calls.append(agent)
            cited = ["unknown-chunk"] if self.invalid_citation else ["chunk-1"]
            return AgentFinding(
                agent=agent,
                status="supported",
                summary=f"Evidence reviewed by {agent}.",
                confidence=0.8,
                reason_codes=["supplier_delay"],
                cited_chunk_ids=cited,
            )
        return response_type(
            summary="Supplier delay creates a high late-delivery risk.",
            risk_band="high",
            recommendations=[
                RecoveryOption(
                    action_type="reroute_inventory",
                    rationale="The cited playbook permits a stock transfer after regional checks.",
                    expected_benefit="Protects selected customer delivery promises.",
                    estimated_cost="Additional transfer cost must be confirmed in simulation.",
                    cited_chunk_ids=["chunk-1"],
                )
            ],
        )


def sample_request() -> DisruptionRequest:
    return DisruptionRequest(
        tenant_id="tenant-a",
        event_id="evt-100",
        disruption_type="supplier_delay",
        summary="Supplier delivery for a popular SKU is delayed.",
        affected_skus=["SKU-42"],
        region="west",
        signals=[
            {
                "source": "supplier",
                "entity_id": "supplier-7",
                "description": "Shipment ETA moved by two days.",
                "observed_at": "2026-12-19T10:00:00Z",
                "attributes": {"delay_hours": 48},
            }
        ],
    )


def test_graph_runs_supervisor_and_all_specialists_with_citations():
    model = FakeModel()
    retriever = FakeRetriever()
    graph = create_graph(InMemorySaver(), {"model": model, "retriever": retriever})

    result = analyze_disruption(
        graph,
        sample_request(),
        "run-100",
    )

    assert result.status == "recommendations_ready"
    assert result.risk_band == "high"
    assert {finding.agent for finding in result.findings} == {
        "inventory",
        "fulfillment",
        "customer_impact",
    }
    assert len(model.agent_calls) == 3
    assert all(query_tenant == "tenant-a" for query_tenant, _ in retriever.queries)
    assert len(result.recommendations) == 1
    assert result.recommendations[0].approval_required is True


def test_graph_drops_unverifiable_citations_and_recommendations():
    model = FakeModel(invalid_citation=True)
    retriever = FakeRetriever()
    graph = create_graph(InMemorySaver(), {"model": model, "retriever": retriever})
    result = analyze_disruption(
        graph,
        sample_request(),
        "run-101",
    )

    assert result.status == "insufficient_evidence"
    assert result.risk_band == "unknown"
    assert result.recommendations == []
    assert all(finding.status == "insufficient_evidence" for finding in result.findings)


def test_graph_returns_no_recommendation_when_retrieval_is_empty():
    model = FakeModel()
    retriever = FakeRetriever(return_evidence=False)
    graph = create_graph(InMemorySaver(), {"model": model, "retriever": retriever})
    result = analyze_disruption(
        graph,
        sample_request(),
        "run-102",
    )

    assert result.status == "insufficient_evidence"
    assert result.evidence == []
    assert result.recommendations == []
    assert result.approval_required is True
