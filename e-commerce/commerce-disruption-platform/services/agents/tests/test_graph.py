# Author: Animesh Kumar Dubey
"""Tests for the collaborative agent workflow, driven by a scripted fake model."""

from __future__ import annotations

import re

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.domain import DisruptionRequest, RecoveryOption, RetrievedEvidence
from app.graph import (
    PeerAnswer,
    PeerQuestion,
    RecommendationDraft,
    ReviewResult,
    SpecialistTurn,
    SupervisorDecision,
    ToolRequest,
    WorkflowLimits,
    analyze_disruption,
    create_graph,
)
from app.risk import RiskModelUnavailableError, RiskScorer

ALL_AGENTS = ["inventory", "fulfillment", "customer_impact"]


def evidence(chunk_id: str = "chunk-1") -> RetrievedEvidence:
    return RetrievedEvidence(
        chunk_id=chunk_id,
        source_id="playbook-1",
        title="Inventory and delivery recovery playbook",
        excerpt="Reroute available stock after checking regional limits.",
        score=0.91,
    )


class FakeRetriever:
    def __init__(self, *, return_evidence: bool = True) -> None:
        self.return_evidence = return_evidence
        self.queries: list[tuple[str, str, list[str]]] = []

    def retrieve(self, tenant_id: str, query: str, categories: list[str], limit: int = 5):
        self.queries.append((tenant_id, query, categories))
        if not self.return_evidence:
            return []
        if query.startswith("tool:"):
            return [evidence("chunk-tool")]
        return [evidence()]


def finding(summary: str = "Evidence reviewed.", **extra) -> SpecialistTurn:
    values = {
        "status": "supported",
        "summary": summary,
        "confidence": 0.8,
        "reason_codes": ["supplier_delay"],
        "cited_chunk_ids": ["chunk-1"],
    }
    values.update(extra)
    return SpecialistTurn(**values)


def question_ids(prompt: str) -> list[str]:
    section = prompt.split("Questions for you:", 1)[1].split("\n", 1)[0]
    return re.findall(r"'id': '([^']+)'", section)


def plan_for(*agents: str):
    return lambda: SupervisorDecision(agents=list(agents), rationale="Chosen for this case.")


def default_draft(citation: str = "chunk-1") -> RecommendationDraft:
    return RecommendationDraft(
        summary="Supplier delay creates a high late-delivery risk.",
        risk_band="high",
        recommendations=[
            RecoveryOption(
                action_type="reroute_inventory",
                rationale="The cited playbook permits a stock transfer after regional checks.",
                expected_benefit="Protects selected customer delivery promises.",
                estimated_cost="Additional transfer cost must be confirmed in simulation.",
                cited_chunk_ids=[citation],
            )
        ],
    )


class ScriptedModel:
    """Answers each structured call from small per-role scripts and records every call."""

    def __init__(self, *, plan=None, coordinate=None, specialist=None, review=None, synth=None):
        self.plan = plan or plan_for(*ALL_AGENTS)
        self.coordinate = coordinate or (
            lambda prompt: SupervisorDecision(proceed_to_review=True, rationale="Enough found.")
        )
        self.specialist = specialist or (lambda agent, mode, prompt: finding(f"{agent} {mode}"))
        self.review = review or (lambda prompt: ReviewResult())
        self.synth = synth or (lambda prompt: default_draft())
        self.calls: list[str] = []

    def generate(self, system_prompt, user_prompt, response_type):
        if response_type is SupervisorDecision:
            if user_prompt.startswith("Call: plan"):
                self.calls.append("plan")
                return self.plan()
            self.calls.append("coordinate")
            return self.coordinate(user_prompt)
        if response_type is SpecialistTurn:
            agent, mode = re.search(r"Specialist role: (\w+); mode: (\w+);", user_prompt).groups()
            self.calls.append(f"{agent}:{mode}")
            return self.specialist(agent, mode, user_prompt)
        if response_type is ReviewResult:
            self.calls.append("review")
            return self.review(user_prompt)
        assert response_type is RecommendationDraft
        self.calls.append("synth")
        return self.synth(user_prompt)


def revise(agent: str) -> ReviewResult:
    return ReviewResult.model_validate(
        {"reviews": [{"agent": agent, "verdict": "revise", "feedback": "Weak."}]}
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


def run(model, retriever=None, limits=None, risk_model=None):
    services = {"model": model, "retriever": retriever or FakeRetriever()}
    if risk_model is not None:
        services["risk_model"] = risk_model
    graph = create_graph(InMemorySaver(), services, limits)
    return analyze_disruption(graph, sample_request(), "run-1")


def test_agents_ask_and_answer_each_other_then_review_revise_and_synthesize():
    def specialist(agent, mode, prompt):
        if agent == "inventory" and mode == "investigate":
            return finding(
                "Stock at DC-2 may cover the gap.",
                questions=[PeerQuestion(to="fulfillment", question="Can DC-2 ship west fast?")],
            )
        if agent == "fulfillment" and mode == "answer":
            answer = PeerAnswer(
                question_id=question_ids(prompt)[0],
                answer="Yes, within 2 days.",
                cited_chunk_ids=["chunk-1"],
            )
            return finding("DC-2 has carrier capacity west.", answers=[answer])
        return finding(f"{agent} {mode}")

    decisions = iter(
        [
            SupervisorDecision(rationale="Let fulfillment answer."),
            SupervisorDecision(proceed_to_review=True, rationale="The question is settled."),
        ]
    )
    review = ReviewResult.model_validate(
        {
            "reviews": [
                {"agent": "inventory", "verdict": "accept", "feedback": "Well cited."},
                {"agent": "customer_impact", "verdict": "revise", "feedback": "Name orders."},
                {"agent": "ghost", "verdict": "revise", "feedback": "Ignored."},
            ]
        }
    )
    model = ScriptedModel(
        specialist=specialist,
        coordinate=lambda prompt: next(decisions),
        review=lambda prompt: review,
    )
    result = run(model)

    assert result.status == "recommendations_ready"
    assert result.risk_band == "high"
    assert [item.agent for item in result.findings] == ALL_AGENTS
    question = next(m for m in result.conversation if m.kind == "question")
    answer = next(m for m in result.conversation if m.kind == "answer")
    assert (question.sender, question.recipient) == ("inventory", "fulfillment")
    assert (answer.sender, answer.recipient, answer.in_reply_to) == (
        "fulfillment",
        "inventory",
        question.id,
    )
    assert answer.cited_chunk_ids == ["chunk-1"]
    revision = next(m for m in result.conversation if m.kind == "revision")
    assert revision.sender == "customer_impact"
    reviewed = [m.recipient for m in result.conversation if m.kind == "review"]
    assert reviewed == ["inventory", "customer_impact"]
    assert result.findings[2].summary == "customer_impact revise"
    # The three specialists investigate in parallel, so their order within that step can vary.
    assert model.calls[0] == "plan"
    assert sorted(model.calls[1:4]) == [
        "customer_impact:investigate",
        "fulfillment:investigate",
        "inventory:investigate",
    ]
    assert model.calls[4:] == [
        "coordinate",
        "fulfillment:answer",
        "coordinate",
        "review",
        "customer_impact:revise",
        "synth",
    ]
    assert result.model_calls == len(model.calls)
    assert result.recommendations[0].approval_required is True


def test_supervisor_briefs_only_the_specialists_it_chooses():
    model = ScriptedModel(plan=plan_for("inventory", "ghost"))
    result = run(model)
    assert [item.agent for item in result.findings] == ["inventory"]
    assert result.conversation[0].content.startswith("Briefing inventory.")


def test_unknown_plan_falls_back_to_all_specialists():
    result = run(ScriptedModel(plan=plan_for("ghost")))
    assert len(result.findings) == 3
    assert any(m.kind == "notice" and "all three" in m.content for m in result.conversation)


def test_questions_to_unknown_or_self_are_refused():
    def specialist(agent, mode, prompt):
        return finding(
            questions=[
                PeerQuestion(to="ghost", question="Who are you?"),
                PeerQuestion(to=agent, question="Talking to myself?"),
            ]
        )

    model = ScriptedModel(specialist=specialist)
    result = run(model)
    assert len([m for m in result.conversation if m.kind == "notice"]) == 6
    assert not any(m.kind == "question" for m in result.conversation)


def test_supervisor_follow_up_is_answered_and_unknown_follow_up_refused():
    decisions = iter(
        [
            SupervisorDecision(
                follow_up_questions=[
                    PeerQuestion(to="customer_impact", question="How many orders are at risk?"),
                    PeerQuestion(to="nobody", question="Hello?"),
                ],
                rationale="Need order impact.",
            ),
            SupervisorDecision(rationale="Nothing more to ask."),
        ]
    )

    def specialist(agent, mode, prompt):
        if mode == "answer":
            return finding(
                "About 120 orders.",
                answers=[
                    PeerAnswer(
                        question_id=question_ids(prompt)[0],
                        answer="About 120 orders.",
                        cited_chunk_ids=["chunk-1", "made-up"],
                    ),
                    PeerAnswer(question_id="not-asked", answer="Ignored."),
                ],
            )
        return finding()

    model = ScriptedModel(specialist=specialist, coordinate=lambda prompt: next(decisions))
    result = run(model)
    answers = [m for m in result.conversation if m.kind == "answer"]
    assert len(answers) == 1
    assert answers[0].recipient == "supervisor"
    assert answers[0].cited_chunk_ids == ["chunk-1"]
    assert any("'nobody'" in m.content for m in result.conversation if m.kind == "notice")
    assert any(m.content == "No open questions." for m in result.conversation)


def test_question_rounds_are_capped():
    def specialist(agent, mode, prompt):
        target = "fulfillment" if agent == "inventory" else "inventory"
        answers = [PeerAnswer(question_id=qid, answer="Noted.") for qid in question_ids(prompt)]
        return finding(answers=answers, questions=[PeerQuestion(to=target, question="More?")])

    model = ScriptedModel(
        plan=plan_for("inventory", "fulfillment"),
        specialist=specialist,
        coordinate=lambda prompt: SupervisorDecision(rationale="Keep talking."),
    )
    result = run(model)
    assert max(m.round for m in result.conversation if m.kind == "answer") == 2
    assert any("Question rounds used up" in m.content for m in result.conversation)
    assert model.calls.count("coordinate") == 2


def test_zero_question_rounds_go_straight_to_review():
    model = ScriptedModel()
    result = run(model, limits=WorkflowLimits(max_question_rounds=0))
    assert "coordinate" not in model.calls
    assert "review" in model.calls
    assert result.status == "recommendations_ready"


def test_call_budget_stops_discussion_and_revision():
    model = ScriptedModel(review=lambda prompt: revise("inventory"))
    result = run(model, limits=WorkflowLimits(max_model_calls=6))
    assert "coordinate" not in model.calls
    assert any("budget reached" in m.content for m in result.conversation)
    assert "inventory:revise" not in model.calls
    assert model.calls[-1] == "synth"
    assert result.model_calls <= 6


def tool_using_model() -> ScriptedModel:
    return ScriptedModel(
        plan=plan_for("inventory"),
        specialist=lambda agent, mode, prompt: finding(
            tool_requests=[ToolRequest(tool="search_evidence", query="tool: more stock")]
        ),
    )


def test_review_runs_when_it_fits_the_budget():
    model = tool_using_model()
    result = run(model, limits=WorkflowLimits(max_model_calls=6, max_question_rounds=0))
    # plan 1 + one specialist turn with a tool round 2 + review 1 + synthesis 1.
    assert model.calls == [
        "plan",
        "inventory:investigate",
        "inventory:investigate",
        "review",
        "synth",
    ]
    assert result.model_calls == 5


def test_review_is_skipped_when_only_synthesis_fits_the_budget():
    model = tool_using_model()
    graph = create_graph(
        InMemorySaver(),
        {"model": model, "retriever": FakeRetriever()},
        WorkflowLimits(max_model_calls=6, max_question_rounds=0),
    )
    state = graph.invoke(
        {
            "request": sample_request().model_dump(),
            "messages": [],
            "findings": {},
            "evidence": {},
            "model_calls": 2,
            "phase": "start",
        },
        config={"configurable": {"thread_id": "budget"}},
    )
    assert "review" not in model.calls
    assert state["model_calls"] == 6


def test_revisions_are_limited_to_the_configured_rounds():
    model = ScriptedModel(review=lambda prompt: revise("inventory"))
    run(model, limits=WorkflowLimits(max_revision_rounds=0))
    assert not any(call.endswith(":revise") for call in model.calls)


def test_tools_add_evidence_and_risk_scores_without_changing_anything():
    def specialist(agent, mode, prompt):
        if "Tool results:" in prompt:
            return finding("Risk checked.", cited_chunk_ids=["chunk-tool"])
        if agent == "inventory":
            return finding(
                tool_requests=[
                    ToolRequest(tool="search_evidence", query="tool: spare carrier capacity"),
                    ToolRequest(
                        tool="risk_score",
                        features={"inventory_coverage_hours": 6, "supplier_delay_hours": 48},
                    ),
                ]
            )
        return finding(
            tool_requests=[
                ToolRequest(tool="risk_score", features={"carrier_delay_hours": -1}),
                ToolRequest(tool="search_evidence"),
            ]
        )

    model = ScriptedModel(
        plan=plan_for("inventory", "fulfillment"),
        specialist=specialist,
        synth=lambda prompt: default_draft("chunk-tool"),
    )
    retriever = FakeRetriever()
    result = run(model, retriever=retriever, risk_model=RiskScorer())
    tools = {m.sender: m.content for m in result.conversation if m.kind == "tool"}
    assert "risk_probability" in tools["inventory"]
    assert "must be finite" in tools["fulfillment"]
    assert "incomplete or unavailable" in tools["fulfillment"]
    assert {item.chunk_id for item in result.evidence} == {"chunk-tool"}
    assert result.recommendations[0].cited_chunk_ids == ["chunk-tool"]
    assert any(query.startswith("tool:") for _, query, _ in retriever.queries)


def test_risk_tool_is_unavailable_without_a_risk_model():
    def specialist(agent, mode, prompt):
        if "Tool results:" in prompt:
            assert "incomplete or unavailable" in prompt
            return finding()
        return finding(
            tool_requests=[ToolRequest(tool="risk_score", features={"supplier_delay_hours": 4})]
        )

    model = ScriptedModel(plan=plan_for("inventory"), specialist=specialist)
    assert run(model).findings[0].status == "supported"


def test_unverifiable_citations_are_replaced_and_recommendations_dropped():
    model = ScriptedModel(
        specialist=lambda a, m, p: finding(cited_chunk_ids=["unknown-chunk"]),
        synth=lambda prompt: default_draft("unknown-chunk"),
    )
    result = run(model)
    assert result.status == "insufficient_evidence"
    assert result.risk_band == "unknown"
    assert all(item.warnings == ["citation_validation_failed"] for item in result.findings)


def test_recommendation_citing_evidence_nobody_shared_is_dropped():
    result = run(ScriptedModel(synth=lambda prompt: default_draft("chunk-other")))
    assert result.recommendations == []
    assert result.status == "insufficient_evidence"


def test_no_retrieved_evidence_means_no_recommendation():
    model = ScriptedModel(specialist=lambda a, m, p: finding(cited_chunk_ids=[]))
    result = run(model, retriever=FakeRetriever(return_evidence=False))
    assert result.evidence == []
    assert result.recommendations == []
    assert result.approval_required is True


def test_tenant_scope_is_used_for_every_search():
    retriever = FakeRetriever()
    run(ScriptedModel(), retriever=retriever)
    assert retriever.queries
    assert all(tenant == "tenant-a" for tenant, _, _ in retriever.queries)


def test_limits_and_services_are_validated():
    with pytest.raises(ValueError, match="max_model_calls"):
        WorkflowLimits(max_model_calls=5)
    with pytest.raises(ValueError, match="negative"):
        WorkflowLimits(max_question_rounds=-1)
    with pytest.raises(ValueError, match="Runtime services"):
        create_graph(InMemorySaver(), None)


class FakeForecaster:
    def __init__(self):
        self.calls = []

    def predict(self, features):
        self.calls.append(features)
        return {"hours_until_stockout": {"p10": 4.0, "p50": 9.0, "p90": 20.0}}


def test_forecast_tool_is_offered_to_inventory_and_fulfillment_only():
    forecast_request = ToolRequest(
        tool="forecast",
        features={
            "on_hand_units": 120.0,
            "daily_demand_units": 300.0,
            "warehouse_backlog_orders": 50.0,
            "ignored_feature": 1.0,
        },
    )

    def specialist(agent, mode, prompt):
        if "Tool results:" in prompt:
            return finding(f"{agent} used the forecast.")
        return finding(tool_requests=[forecast_request])

    forecaster = FakeForecaster()
    model = ScriptedModel(specialist=specialist)
    graph = create_graph(
        InMemorySaver(),
        {"model": model, "retriever": FakeRetriever(), "forecaster": forecaster},
    )
    result = analyze_disruption(graph, sample_request(), "run-forecast")
    tools = {m.sender: m.content for m in result.conversation if m.kind == "tool"}
    assert "'p50': 9.0" in tools["inventory"]
    assert "'p50': 9.0" in tools["fulfillment"]
    assert "incomplete or unavailable" in tools["customer_impact"]
    assert len(forecaster.calls) == 2
    assert forecaster.calls[0].on_hand_units == 120
    assert isinstance(forecaster.calls[0].warehouse_backlog_orders, int)


@pytest.mark.parametrize(
    ("features", "message"),
    [
        ({"daily_demand_units": 10.0}, "missing features: on_hand_units"),
        ({"on_hand_units": -5.0, "daily_demand_units": 10.0}, "must be finite"),
        ({"on_hand_units": float("inf"), "daily_demand_units": 1.0}, "infinity"),
    ],
)
def test_forecast_tool_reports_bad_inputs_instead_of_guessing(features, message):
    def specialist(agent, mode, prompt):
        if "Tool results:" in prompt:
            assert message in prompt
            return finding()
        return finding(tool_requests=[ToolRequest(tool="forecast", features=features)])

    model = ScriptedModel(plan=plan_for("inventory"), specialist=specialist)
    graph = create_graph(
        InMemorySaver(),
        {"model": model, "retriever": FakeRetriever(), "forecaster": FakeForecaster()},
    )
    assert analyze_disruption(graph, sample_request(), "run-x").findings[0].status == "supported"


def test_unavailable_risk_model_is_reported_as_a_tool_error():
    class Unavailable:
        def predict(self, features):
            raise RiskModelUnavailableError("registry down at 10.0.0.9")

    def specialist(agent, mode, prompt):
        if "Tool results:" in prompt:
            assert "risk model unavailable" in prompt
            assert "10.0.0.9" not in prompt
            return finding()
        return finding(
            tool_requests=[ToolRequest(tool="risk_score", features={"supplier_delay_hours": 4})]
        )

    model = ScriptedModel(plan=plan_for("inventory"), specialist=specialist)
    assert run(model, risk_model=Unavailable()).findings[0].status == "supported"
