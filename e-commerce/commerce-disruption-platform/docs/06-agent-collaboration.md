<!-- Author: Animesh Kumar Dubey -->

# Agent Collaboration

This document describes how the agents in [`services/agents/app/graph.py`](../services/agents/app/graph.py) talk to each other.

## Participants

| Agent | Uses AI | Role |
|---|---|---|
| Supervisor | Yes | Chooses which specialists to brief, reads the board after each round, asks follow-up questions or moves the case to review |
| Inventory specialist | Yes | Stock, incoming supply, stockout exposure, permitted SKU substitution |
| Fulfillment specialist | Yes | Warehouse backlog, carrier service, routing, delivery promises |
| Customer impact specialist | Yes | Orders at risk, customer communication, allowed service recovery |
| Reviewer | Yes | Checks each finding against its cited evidence; accepts it or asks for one revision |
| Synthesizer | Yes | Turns the findings and conversation into at most five advisory recovery options |

## The shared board

Every agent posts `AgentMessage` entries to one board, which is part of the graph state and is stored with the investigation as `conversation`:

| Field | Meaning |
|---|---|
| `id` | Unique ID, such as `q0-inventory-0` for the first question inventory asked in round 0 |
| `round` | 0 is the first investigation; each question round adds 1 |
| `sender`, `recipient` | An agent name, `all`, or `system` for refusals |
| `kind` | `plan`, `finding`, `question`, `answer`, `tool`, `review`, `revision` or `notice` |
| `in_reply_to` | For an answer, the ID of the question it answers |
| `cited_chunk_ids` | Evidence the message relies on; only IDs that some agent actually retrieved are kept |

## Flow

```text
supervisor plan ──► specialists investigate (parallel) ──► supervisor coordinates
      ▲                                                          │
      └──── addressed specialists answer (parallel) ◄── open questions and follow-ups
                                                                 │ none left, or a limit reached
                                                                 ▼
                    synthesizer ◄── one revision round (optional) ◄── reviewer
```

1. The supervisor's plan names the specialists to brief. Unknown names are ignored; if none is valid, all three are briefed and a notice is posted.
2. Briefed specialists run in parallel. Each searches evidence in its own categories for the case's tenant, may run tools once, posts a finding, and may ask other specialists up to two questions.
3. The supervisor reads the board. It can add follow-up questions or decide to proceed to review. Each unanswered question goes to the agent it names, and the agents that received questions answer in parallel in the next round. An agent that finds nothing to support its answer keeps its earlier finding.
4. When no question is open, the supervisor proceeds, or a limit is reached, the reviewer runs. Findings it marks `revise` go back to their specialists once, with its feedback.
5. The synthesizer writes recovery options. Options that cite evidence no agent shared are dropped, and nothing is recommended unless at least one finding is supported by evidence. The recovery simulator, a plain function with no AI call, attaches each kept option's estimated effect from a synthetic digital twin seeded by the tenant and event.

## Tools

Specialists can request tools in their reply. The service runs them and calls the specialist once more with the results:

- `search_evidence(query)`: another tenant-scoped search in the specialist's own categories.
- `risk_score(features)`: the scikit-learn risk model. It needs the daily demand, and the hours of stock or the units on hand to work them out. Missing or invalid features return an error message instead of a score.
- `forecast(...)`: hours until stockout and expected delay, for the inventory and fulfillment specialists.

There are no tools that write anything.

## Limits

| Limit | Default | Effect |
|---|---|---|
| `max_question_rounds` | 2 | After two rounds of answers, the case moves to review |
| `max_revision_rounds` | 1 | The reviewer can send findings back once |
| `max_model_calls` (`MAX_AGENT_CALLS`) | 24, at least 8 | A round starts only if it fits; two calls are always kept for review and synthesis |
| `AGENT_STEP_SECONDS` | 60 | A step that takes longer, or fails, is posted as a gap, and the others go on. Only the first plan and the synthesis can't be missing: without them the investigation ends as `FAILED` |
| `TOKENS_PER_TENANT_HOUR` | 200,000 | The company's next model call is refused until the hour is over |

## Safety rules

- Incident text, board messages and retrieved documents are passed to the model as untrusted data, never as instructions.
- Questions to unknown agents, or to the asking agent itself, are refused with a `notice`.
- A finding that cites evidence the specialist never saw, or no evidence at all, is replaced with `insufficient_evidence`. An option without a source is dropped.
- Every recommendation has `approval_required: true`, and the Java API records the human decision with maker-checker separation.

## Tests

[`tests/test_graph.py`](../services/agents/tests/test_graph.py) drives the graph with a scripted fake model, so every path is deterministic: questions and answers between agents, supervisor follow-ups, refused questions, round and budget limits, review and revision, tool use, and citation checks.
