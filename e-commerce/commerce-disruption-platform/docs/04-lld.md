<!-- Author: Animesh Kumar Dubey -->

# Low-Level Design

> Everything in this design is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI but has never been applied to a real cloud account; see the [cloud deployment guide](07-cloud-deployment.md). See [What is built](../README.md#what-is-built) and [Planned work](../README.md#planned-work) in the README.

## Diagrams

These diagrams describe the code as it is today. Their PlantUML sources sit beside the images in [architecture/](architecture/), and [render.sh](architecture/render.sh) redraws them.

### Components

![Components of the console, Java API and agent service, and what each depends on](architecture/lld-components.png)

### Sign-in, investigation and approval

![Sequence from sign-in through an investigation to an approval decision](architecture/lld-investigation-sequence.png)

### Kafka event intake

![Event intake: validation, exactly-once handling per event id, correlation and the dead-letter topic](architecture/lld-event-intake-sequence.png)

### How the agents talk to each other

![Rounds of the agent conversation, with the review, the single revision and the limits](architecture/lld-agent-conversation.png)

See [Agent collaboration](06-agent-collaboration.md) for the message format and rules.

### Data model

![PostgreSQL tables, Qdrant points and the agent service contracts](architecture/lld-data-model.png)

## Service responsibilities

### Java commerce API

- Authenticate JWTs and map verified tenant and roles.
- Accept events and enforce schema, size, idempotency, and freshness constraints.
- Create/query disruption cases and their event timeline.
- Invoke the private Python workflow with a service identity and trace context.
- Evaluate deterministic action policies and maker-checker approvals.
- Persist approvals and append-only decision/audit records.
- Expose case state and evidence to the React console.

### Python AI workflow service

- Validate a strict request contract and enforce per-run timeouts and token budgets.
- Run the LangGraph supervisor, specialists, RAG, model inference, and recommendation coordinator.
- Persist resumable graph state and run metadata in PostgreSQL in deployed environments.
- Return structured findings, citations, model metadata, uncertainty, and explicit missing-evidence flags.
- Never execute an external write tool.
- Assess each operational event on `POST /internal/v1/events/assess`: zero-shot triage (keyword rules by default, a Hugging Face model with `TRIAGE_PROVIDER=huggingface`) and an IsolationForest anomaly score over a bounded per-tenant window. Java calls it before storing the event and keeps going without it if the call fails.
- Forecast hours until stockout and delivery delay (P10, P50, P90) on `POST /internal/v1/forecasts` and as an agent tool.
- Explain each risk score with exact linear SHAP contributions in log-odds space, and load a registered MLflow model when `RISK_MODEL_URI` is set.

## Proposed API contracts

| Method and path | Purpose | Authorization |
|---|---|---|
| `POST /api/v1/events` | Submit a versioned order/inventory/shipment event | Service or `operations:write`; tenant scope required |
| `GET /api/v1/cases` | List cases filtered by permitted tenant and role | `operations:read` |
| `GET /api/v1/cases/{caseId}` | Read case timeline, findings, and sources | Resource-level tenant check |
| `POST /api/v1/cases/{caseId}/investigations` | Start or resume analysis idempotently | `investigation:run` |
| `POST /api/v1/cases/{caseId}/simulations` | Run a sandbox-only what-if scenario | `simulation:run` |
| `POST /api/v1/cases/{caseId}/approvals` | Approve/reject a proposal with reason | `approval:write`; distinct maker/checker identities |
| `POST /internal/v1/agent-runs` | Java-to-Python private service call | Workload identity or short-lived service JWT |
| `POST /internal/v1/knowledge/documents` | Ingest/version policy and playbook sources | Restricted ingestion identity |
| `GET /health/live`, `GET /health/ready` | Liveness and dependency readiness | Public only for liveness; readiness internal |

## Core data records

- **DisruptionCase:** case ID, tenant ID, status, severity, creation/update times, correlation keys, and source event IDs.
- **OperationalEvent:** event ID, tenant, event type/version, occurred/received times, entity keys, payload hash, and idempotency key.
- **AgentRun:** run/thread ID, case ID, workflow version, state, start/end time, token/cost metadata, and error code.
- **AgentFinding:** specialist name, structured conclusion, confidence, feature/reason codes, evidence references, and warnings.
- **EvidenceReference:** source ID/version, chunk ID, excerpt hash, retrieval score, and URI/locator. Store only safe excerpts in application output.
- **Recommendation:** action type, affected order/SKU/location scope, expected benefits/costs, assumptions, expiration, risk, and `approval_required=true`.
- **SimulationResult:** scenario ID, deterministic input snapshot/version, before/after metrics, constraints checked, and result hash.
- **ApprovalDecision:** approver subject, role, decision, reason, timestamps, policy version, and maker identity.

## Agent graph state

The graph state is typed and versioned. It contains case and tenant identifiers, authorized factual snapshots, selected specialists, findings, evidence references, ML score/reason codes, proposed options, conflicts, and token/time budgets. Raw prompts and secrets are never stored in state. Workflow state is checkpointed under an opaque run ID; authorization is re-evaluated when a run resumes.

## Specialist contract

Each specialist receives only the subset of case facts it needs, plus retriever/tool interfaces scoped to the tenant and source classification. It returns a validated `AgentFinding`. If evidence is insufficient, the agent must return `insufficient_evidence` rather than fabricate a result. A specialist may call only read-only tools. The graph limits parallelism, retry count, total LLM calls, and wall-clock time.

## RAG pipeline

1. Ingestion verifies source ownership, tenant, classification, version, and content type.
2. Text is normalized and chunked with stable source/chunk IDs.
3. Embeddings are generated by a configured embedding provider and written to Qdrant with mandatory payload metadata.
4. Query construction combines task intent, order/SKU/region filters, and tenant/source ACL filters.
5. Retrieval returns top-k candidates; optional reranking is applied before the context budget is enforced.
6. The LLM sees retrieved excerpts as untrusted evidence with explicit instruction hierarchy.
7. Output citations are checked against retrieved source IDs; unsupported statements are rejected or marked uncertain.

## Kafka topics and handling

- `commerce.orders.v1`, `commerce.inventory.v1`, `commerce.shipments.v1`, `commerce.suppliers.v1`
- `disruptions.detected.v1`, `disruptions.analysis.requested.v1`, `disruptions.analysis.completed.v1`
- `disruptions.approvals.recorded.v1`, `disruptions.dlq.v1`

The built intake uses one topic, `commerce.operational-events`, with `commerce.operational-events.dlt` for dead letters; the topic list above is the wider target. Each stored event carries the advisory triage columns from migration V6: `triage_urgency`, `triage_category`, `triage_category_matches`, `anomaly_score`, `anomalous` and `assessed_by`, all empty when the agent service could not be reached.

Events use schema versioning, tenant and event IDs, occurred time, trace ID, and idempotency key. Consumers commit only after durable processing; retries are bounded; poison events move to DLQ with redacted diagnostics.

## Error model

Errors are returned with a stable code, safe message, correlation ID, and retryability flag. Examples: `INVALID_EVENT`, `TENANT_SCOPE_DENIED`, `DUPLICATE_EVENT`, `DEPENDENCY_UNAVAILABLE`, `MODEL_TIMEOUT`, `RETRIEVAL_UNAVAILABLE`, `INSUFFICIENT_EVIDENCE`, `POLICY_REJECTED`, and `APPROVAL_CONFLICT`. Provider messages, prompts, tokens, and sensitive payloads are not returned to clients.
