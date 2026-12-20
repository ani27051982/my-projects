<!-- Author: Animesh Kumar Dubey -->

# Technology Choices and Rationale

> Everything in this design is built and tested except deployment to a managed cloud (EKS, GKE or AKS). See [What is built](../README.md#what-is-built) in the README.

| Concern | Choice | Why it fits |
|---|---|---|
| Business API and identity enforcement | Java 21, Spring Boot, Spring Security OAuth2 Resource Server | Strong typing and mature API/security ecosystem; owns tenant checks, business invariants, approval records, and action boundaries. |
| AI and data science | Python 3.12, FastAPI, scikit-learn, PyTorch | Python has the strongest practical ecosystem for feature engineering, model evaluation, embeddings, and inference APIs. |
| Agent workflow | LangGraph with PostgreSQL-backed checkpointing | Models explicit graph state, specialist routing, resumable runs, and human-in-the-loop pauses without making free-form agents the system of record. In-memory checkpoints are for tests only; durable persistence is required for deployed workflows. |
| LLM | Provider adapter; OpenAI-compatible API for local development, with cloud adapters | Keeps prompts and structured output contracts separate from provider credentials; allows model selection per deployment and avoids hardwiring business logic to one vendor. |
| Vector retrieval | Qdrant | Dedicated vector search, payload metadata filters, and a simple local container for development. Tenant and document-scope filters are mandatory on every query. |
| Transactional data | PostgreSQL | Stores normalized order snapshots, cases, approvals, workflow references, and append-only decision records. |
| Cache and idempotency | Redis | Suitable for short-lived deduplication keys, rate limits, and cached read models; never the only durable record of a business decision. |
| Event backbone | Kafka-compatible event stream | Decouples order, inventory, fulfillment, and risk producers from consumers; supports replay and dead-letter handling. |
| UI | React and TypeScript | Operations console for event timelines, evidence, risk scores, simulation comparisons, and approval decisions. |
| Packaging and runtime | Docker, Kubernetes, Helm | Reproducible local services and a portable deployment model across EKS, GKE, and AKS. |
| CI and quality | GitHub Actions, pytest, JUnit, frontend tests, coverage reporting | Enforces lint, unit/integration checks, image builds, and measured coverage. Coverage is generated from reports rather than represented by a hand-written README percentage. |
| Observability | OpenTelemetry traces/metrics/logs with Prometheus and Grafana in the local profile | Captures API, event, agent-step, retrieval, model, and approval latency with correlation IDs. Avoid logging raw customer data or secrets. |

## AI/ML separation of responsibilities

- **Predictive ML:** estimate stockout, late-delivery, and cancellation risk from structured operational features. Begin with a scikit-learn baseline and compare it with a PyTorch time-series model when historical event volume justifies the additional complexity.
- **RAG:** retrieve versioned supplier contracts, operational playbooks, substitution rules, and customer-care policies from Qdrant. Return source IDs and excerpts with every retrieval result.
- **LLM:** classify evidence, create structured findings, explain trade-offs, and synthesize a recommendation grounded in retrieved sources and tool results.
- **Policy engine:** deterministic Java checks decide whether a proposed action is allowed and whether approval is required. The model cannot override these checks.
- **Simulation:** deterministic sandbox code estimates expected consequences. The LLM may explain the result but cannot invent simulation output.

## Cloud portability

Use common application containers and Helm values with cloud-specific infrastructure modules:

| Capability | AWS | Google Cloud | Azure |
|---|---|---|---|
| Kubernetes | EKS | GKE | AKS |
| Event streaming | MSK or Kafka-compatible managed service | Managed Kafka-compatible service | Event Hubs Kafka endpoint |
| PostgreSQL | RDS for PostgreSQL | Cloud SQL for PostgreSQL | Azure Database for PostgreSQL |
| Redis | ElastiCache | Memorystore | Azure Managed Redis |
| Object storage | S3 | Cloud Storage | Blob Storage |
| LLM adapter | Bedrock | Vertex AI | Azure OpenAI |
| Vector database | Qdrant Cloud or isolated Qdrant cluster | Qdrant Cloud or isolated Qdrant cluster | Qdrant Cloud or isolated Qdrant cluster |

Cloud-specific deployment is a later milestone. Local Compose and one Kubernetes target come first; credentials, endpoints, and cloud resources are never embedded in source code.
