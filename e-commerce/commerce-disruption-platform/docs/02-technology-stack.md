<!-- Author: Animesh Kumar Dubey -->

# Technology Choices and Rationale

> Everything in this design is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI but has never been applied to a real cloud account; see the [cloud deployment guide](07-cloud-deployment.md). See [What is built](../README.md#what-is-built) and [Planned work](../README.md#planned-work) in the README.

| Concern | Choice | Why it fits |
|---|---|---|
| Business API and identity enforcement | Java 21, Spring Boot, Spring Security OAuth2 Resource Server | Strong typing and mature API/security ecosystem; owns tenant checks, business invariants, approval records, and action boundaries. |
| AI and data science | Python 3.12, FastAPI, scikit-learn, Hugging Face (transformers, sentence-transformers), PyTorch on CPU | scikit-learn covers the risk model, quantile forecaster and IsolationForest anomaly detector; Hugging Face supplies open embeddings and a zero-shot classifier for event triage without a paid API. |
| Model operations | MLflow, own evaluation suite | MLflow records metrics, signatures and registered model versions; the evaluation suite scores agent runs on fixed cases and gates CI. |
| Open LLM serving | vLLM (OpenAI-compatible) on a GPU node | Lets the agents run on an open model such as Qwen2.5-7B-Instruct with schema-guided JSON, instead of a hosted API. |
| Cloud infrastructure | Terraform per cloud, Helm values per cloud, External Secrets Operator | One root module each for AWS, Azure and GCP; CI checks them without credentials and never applies them. |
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

- **Predictive ML:** scikit-learn models on structured operational features: a logistic risk model with exact SHAP explanations, a HistGradientBoosting quantile forecaster for hours until stockout and delivery delay, and an IsolationForest that scores how unusual each event is. A PyTorch time-series model is worth comparing once real event history exists.
- **Hugging Face:** sentence-transformers embeddings (`all-MiniLM-L6-v2`) as an open alternative to OpenAI embeddings, and a zero-shot classifier that triages each incoming event's urgency and checks its declared type.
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
| LLM adapter | Bedrock, or vLLM on a GPU node | Vertex AI, or vLLM on a GPU node | Azure OpenAI, or vLLM on a GPU node |
| ML tracking | SageMaker managed MLflow or self-hosted MLflow | Vertex AI Experiments or self-hosted MLflow | Azure Machine Learning (MLflow) or self-hosted MLflow |
| Vector database | Qdrant Cloud or isolated Qdrant cluster | Qdrant Cloud or isolated Qdrant cluster | Qdrant Cloud or isolated Qdrant cluster |

Terraform for all three clouds is in [deploy/terraform](../deploy/terraform/), and the [cloud deployment guide](07-cloud-deployment.md) has the step-by-step instructions and the full table of recommended managed services. Credentials, endpoints and cloud resources are never embedded in source code.
