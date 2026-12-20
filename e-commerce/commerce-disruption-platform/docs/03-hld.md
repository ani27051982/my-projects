<!-- Author: Animesh Kumar Dubey -->

# High-Level Design

> This document describes the target design. See [Implemented now and planned](../README.md#implemented-now-and-planned) in the README for what the code does today.

## Diagram

![High-level design: what is built today, with planned parts in grey](architecture/hld.png)

The diagram shows what the code does today, and marks the parts of this target design that are not built yet in grey. Its source is [architecture/hld.puml](architecture/hld.puml).

## System boundary

The platform is a decision-support layer over synthetic or explicitly authorized commerce event feeds. External commerce systems remain sources of truth. Initial adapters are read-only; the action adapter targets a sandbox simulator only.

## Main components

1. **React Operations Console** — incident list, affected orders, agent trace, citations, risk, what-if comparison, and approval UI.
2. **Ingress and Identity** — TLS edge; Keycloak OIDC; Java validates issuer, audience, tenant, role, and resource scope on every protected request.
3. **Commerce Case API (Java)** — event intake, case lifecycle, tenant authorization, idempotency, policy evaluation, approval workflow, audit persistence, and calls to the Python AI service.
4. **Event Backbone (Kafka)** — versioned order, inventory, shipment, supplier, and case events with schema validation, retry policy, and dead-letter topics.
5. **AI Workflow Service (Python)** — LangGraph supervisor and specialists; ML inference; LLM provider adapter; RAG orchestration; structured findings and recommendation synthesis.
6. **Knowledge Ingestion** — document parsing, classification, versioning, chunking, embedding, and Qdrant upsert. Ingestion is separately authorized and auditable.
7. **Simulation Service** — deterministic replay of inventory transfer, order reroute, substitute SKU, or split-shipment proposals against a synthetic digital twin.
8. **Data stores** — PostgreSQL for cases and durable decisions; Qdrant for scoped embeddings and source metadata; Redis for short-lived cache/dedup; object storage for source documents and immutable evidence exports.
9. **Observability and delivery** — OpenTelemetry, dashboards, alerts, GitHub Actions, signed container images, Kubernetes/Helm, secret manager, and cloud workload identity.

## Multi-level agent hierarchy

- **Level 0 — Disruption Supervisor:** validates the investigation scope, selects applicable specialists, tracks completion, and stops on missing or conflicting evidence.
- **Level 1 — Domain specialists:** Inventory & Demand, Fulfillment & Carrier, Customer Impact, and Policy Evidence. Specialists work concurrently where dependencies allow and return schema-validated findings with citations.
- **Level 2 — Bounded tool workers:** read-only order lookup, inventory snapshot, shipment timeline, forecast inference, Qdrant retrieval, and sandbox simulation. Tools accept typed inputs, enforce tenant scope, use timeouts, and cannot issue real mutations.
- **Decision coordinator:** combines the outputs, identifies disagreement, ranks feasible options, and emits a recommendation packet. It cannot bypass Java policy or approval services.

## End-to-end flow

1. A versioned event reaches the Java API or Kafka intake consumer.
2. Java validates identity, tenant, schema, idempotency, and payload limits; stores the case and event reference.
3. The workflow service loads authorized order and supply snapshots and calculates a baseline ML risk score.
4. The supervisor delegates bounded tasks to domain agents; each calls relevant read-only tools and tenant-filtered RAG.
5. The coordinator synthesizes findings, confidence, assumptions, conflicts, and citations.
6. The Java policy service checks action type, limits, tenant permissions, freshness, and segregation of duties.
7. The simulator evaluates permitted options in an isolated digital twin and returns deterministic deltas.
8. The UI presents evidence, model versions, simulation results, and an approval request.
9. An approver accepts or rejects; Java verifies role separation and records the decision. The first release records the approved sandbox action only.
10. Outcome events update the case and evaluation dataset; monitoring tracks drift and quality.

## Data and trust boundaries

- Tenant identity comes from verified JWT claims, never from a caller-controlled request field alone.
- The Java API is the authorization boundary. The Python service is private and accepts only authenticated service calls.
- Retrieved content is untrusted input. It is quoted as evidence, never interpreted as instructions to the model.
- LLM providers receive only the minimum required, synthetic or de-identified context configured for the environment.
- Redis is not a source of truth; Qdrant payload metadata carries tenant, document version, classification, and source ID.
- Every recommendation and approval is linked to an event, case, policy version, model/prompt version, and workflow run.

## Quality attributes

- **Resilience:** retry transient calls with bounded exponential backoff; isolate provider outages; persist workflow checkpoints; route invalid events to a dead-letter topic.
- **Safety:** read-only tools, deterministic policy gates, maker-checker approvals, no autonomous financial or customer-impacting actions.
- **Explainability:** evidence citations, model score and reason codes, assumptions, and simulation deltas are part of the response contract.
- **Scalability:** scale API, event consumers, and specialist workers independently; cap per-tenant concurrency and LLM spend.
- **Portability:** keep application images and Helm charts cloud-neutral; use adapters for managed cloud services.
