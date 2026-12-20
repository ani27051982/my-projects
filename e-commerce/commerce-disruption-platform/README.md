<!-- Author: Animesh Kumar Dubey -->

# Commerce Disruption Intelligence & Recovery Platform

[![CI](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Python coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-python.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Java coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-java.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Frontend coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-frontend.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](../../LICENSE)

An e-commerce operations platform that detects order and fulfillment disruptions, predicts customer and inventory impact, gathers policy-grounded evidence, and presents recovery options for human approval. Its AI agents investigate together: a supervisor briefs specialists, the specialists question and answer each other on a shared board, a reviewer challenges weak findings, and a synthesizer proposes recovery options. The agents only read and recommend; they never change orders, inventory, refunds, or shipments.

![High-level design](docs/architecture/hld.png)

## Code by language

- **Java business API:** [source and tests](services/api-java/src), [Maven build](services/api-java/pom.xml), [container](services/api-java/Dockerfile)
- **Python AI/ML service:** [application source](services/agents/app), [tests](services/agents/tests), [container](services/agents/Dockerfile)
- **React console:** [TypeScript source](frontend/src), [install and run guide](frontend/README.md), [container](frontend/Dockerfile)
- **Local platform:** [Docker Compose](docker-compose.yml), [local Keycloak realm](infra/keycloak/commerce-realm.json), [observability config](infra/observability/), [end-to-end check](infra/e2e/check_platform.py)
- **Kubernetes:** [Helm chart and kind setup](deploy/), with [values for AWS, Azure and GCP](deploy/helm/commerce-platform/)
- **Cloud infrastructure:** [Terraform for AWS, Azure and GCP](deploy/terraform/), [cloud deployment guide](docs/07-cloud-deployment.md)
- **AI/ML:** [event triage](services/agents/app/triage.py), [anomaly detection](services/agents/app/anomaly.py), [forecaster](services/agents/app/forecast.py), [risk model with SHAP](services/agents/app/risk.py), [MLflow training](services/agents/app/training/), [agent evaluation suite](services/agents/app/evaluation.py) and its [fixed cases](services/agents/evals/cases/)

## Architecture documentation

- [Try it yourself](#try-it-yourself): run it locally with a real AI model
- [Business problem and product scope](docs/01-business-problem.md)
- [Technology choices and rationale](docs/02-technology-stack.md)
- [HLD](docs/03-hld.md)
- [LLD](docs/04-lld.md)
- [Development, testing, and deployment](docs/05-delivery-and-deployment.md)
- [Agent collaboration](docs/06-agent-collaboration.md)
- [Cloud deployment on AWS, Azure and GCP, with recommended managed services](docs/07-cloud-deployment.md)
- Diagrams: [HLD](docs/architecture/hld.png), [components](docs/architecture/lld-components.png), [sign-in, investigation and approval sequence](docs/architecture/lld-investigation-sequence.png), [event intake](docs/architecture/lld-event-intake-sequence.png), [agent conversation](docs/architecture/lld-agent-conversation.png), [data model](docs/architecture/lld-data-model.png)

## Technology stack

Java 21 and Spring Boot 4.2 for authenticated commerce APIs, tenant enforcement, Kafka event intake, idempotency, policy checks, and maker-checker approval decisions. Python 3.12, FastAPI, and LangGraph run the agent workflow and retrieval-augmented evidence. scikit-learn provides the risk model (with exact SHAP explanations), a quantile stockout and delay forecaster, and an IsolationForest that flags unusual events. Hugging Face models give open embeddings (sentence-transformers) and zero-shot event triage, and the agents can run on an open model served by vLLM instead of OpenAI. MLflow tracks and registers the models, and an evaluation suite scores the agents on fixed cases. React and TypeScript provide the operations console. PostgreSQL stores cases, decisions, and durable workflow checkpoints; Qdrant stores tenant-filtered vector evidence; Redis holds idempotency keys; Redpanda provides Kafka locally; Keycloak issues OIDC tokens. OpenTelemetry, Jaeger, Prometheus and Grafana cover tracing and metrics. Docker Compose runs the whole platform locally, a Helm chart deploys it to Kubernetes, and Terraform describes the cloud setup for AWS, Azure and GCP.

## How the agents work together

The [agent workflow](services/agents/app/graph.py) is one LangGraph graph with a shared message board that every agent reads and writes:

1. **Supervisor (AI):** reads the case and decides which specialists to brief.
2. **Specialists (AI, in parallel):** inventory, fulfillment and customer impact each search their own tenant-scoped evidence, post a cited finding, and may ask another specialist a question by name.
3. **Discussion:** the supervisor reads the board, adds its own follow-up questions if needed, and sends each open question to the agent it names. That agent answers with its evidence, and may ask something back.
4. **Reviewer (AI):** checks every finding against its cited evidence and can send a weak one back for one revision.
5. **Synthesizer (AI):** writes up to five recovery options from the whole conversation. The recovery simulator then attaches each option's estimated effect (orders protected, delay before and after, cost) from a synthetic digital twin. Each option needs human approval.

Specialists can call read-only tools: a further evidence search, the risk scoring model (which explains each score with SHAP contributions), and, for the inventory and fulfillment specialists, the stockout and delay forecaster. Hard limits make every run end: at most 2 rounds of questions, 1 revision round, and a cap on AI calls (`MAX_AGENT_CALLS`, 24 by default). Questions to unknown agents are refused, and any finding, answer or option that cites evidence nobody retrieved is dropped. The API returns the whole conversation, and the console shows it beside the case.

See [Agent collaboration](docs/06-agent-collaboration.md) for the message format, routing rules and limits.

## What is built

Everything in the [design documents](docs/) is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI, but it has never been applied to a real cloud account, because that costs money. See [Planned work](#planned-work) for what comes next.

| Area | What it does |
|---|---|
| Java API | Cases with an optional `Idempotency-Key`, so a repeated request returns the first case instead of a duplicate; case timeline; investigation hand-off to the agent service; maker-checker approvals that must pass deterministic policy checks; knowledge document upload for editors; tenant taken only from the signed token; role checks; CORS for the console |
| Event intake | Kafka (Redpanda locally) consumer for versioned operational events: validation, a freshness window, exactly-once handling per event id, correlation into open cases, two retries, then a dead-letter topic |
| Agent service | Agents that talk to each other (AI supervisor, three specialists, reviewer, synthesizer) with read-only tools and hard limits; a recovery simulator that attaches estimated effects to every option; risk scoring model; tenant-filtered retrieval; sample playbooks loaded at startup |
| Console | OIDC sign-in with PKCE; case list; create a case; investigation panel with the agents' conversation and simulated options; approval screen with policy feedback; case timeline |
| Observability | OpenTelemetry traces and metrics from both services, through a collector to Jaeger and Prometheus, with a provisioned Grafana dashboard |
| AI/ML | Zero-shot event triage (urgency, and a category check against the declared type) with a Hugging Face model or deterministic keyword rules; IsolationForest anomaly score per event over the tenant's recent stream; quantile forecaster (P10, P50, P90) for hours until stockout and delivery delay; risk model with exact SHAP explanations; open embeddings with sentence-transformers; agents on an open model through vLLM; MLflow tracking and model registry; an evaluation suite that scores agent runs on 8 fixed cases, including a prompt injection and a cross-tenant leak |
| Deployment | Docker Compose for the whole platform; a [Helm chart](deploy/) with network policies that CI installs in a kind cluster; [Terraform for AWS, Azure and GCP](deploy/terraform/) (Kubernetes with an optional GPU pool, PostgreSQL, Redis, Kafka, secrets, registry, MLflow storage) with Helm values per cloud, checked in CI and never applied |

### AI/ML in the platform

Every model here is advisory. It informs a person or an agent, and never moves an order, approves a decision or changes policy.

| Model | Library | Where it runs | What it is used for |
|---|---|---|---|
| Event triage | Hugging Face `transformers` zero-shot (`typeform/distilbert-base-uncased-mnli`), or keyword rules by default | Every Kafka event, called by the Java API during intake | Urgency, and a warning when the text reads like another disruption type. Shown on the case timeline |
| Anomaly detection | scikit-learn IsolationForest | Every Kafka event | Flags events that are unusual for the tenant's recent stream, such as a sudden burst |
| Stockout and delay forecaster | scikit-learn HistGradientBoosting, quantile loss | Agent tool and `POST /internal/v1/forecasts` | Hours until stockout and expected delay, with a P10 to P90 range |
| Risk model | scikit-learn logistic regression | Agent tool and `POST /internal/v1/risk/score` | Disruption risk with exact SHAP contributions per feature |
| Embeddings | OpenAI, or Hugging Face sentence-transformers (`all-MiniLM-L6-v2`) | Knowledge ingestion and retrieval in Qdrant | Tenant-filtered evidence search |
| Agent language model | OpenAI, or any open model served by vLLM (for example `Qwen/Qwen2.5-7B-Instruct`) | Supervisor, specialists, reviewer and synthesizer | The agents' conversation and recovery options |
| Model tracking | MLflow | `python -m app.training.train_risk --register`, and the `ml` Compose profile | Metrics, signatures and the `commerce-risk-model` registry. Set `RISK_MODEL_URI` to serve a registered version |
| Agent evaluation | Own scorer over 8 fixed cases | CI gate on every change | Grounding, specialist coverage, valid actions, policy limits, prompt-injection resistance and tenant isolation |

All models are trained on seeded synthetic data. With `LLM_PROVIDER=vllm` and `EMBEDDING_PROVIDER=huggingface`, the platform runs without any OpenAI key. The Hugging Face models need the agent image built with `INSTALL_ML=true`.

### Policy checks

An approval must name the recovery action and its estimated cost. The [policy](services/api-java/src/main/resources/application.yml) (`commerce.policy`) lists the allowed actions and a cost limit per tenant, and holding for review may not carry a cost. The `demo-retail` tenant allows all four actions up to 2,500. A failed check returns `422 POLICY_CHECK_FAILED` with the reasons, and the policy version is saved with every approval.

### Operational events

Producers publish JSON to `commerce.operational-events`:

```json
{"schemaVersion": 1, "eventId": "evt-1", "tenantId": "demo-retail", "source": "carrier",
 "disruptionType": "carrier_outage", "entityId": "hub-7", "summary": "Hub 7 closed by flooding",
 "occurredAt": "2026-12-20T05:00:00Z", "correlationKey": "hub-7"}
```

Events with the same `correlationKey` join the same open case; an event id is processed once per tenant. Events that can never succeed go straight to `commerce.operational-events.dlt`, and others go there after two retries.

## Planned work

These are not built yet:

1. **Learning from approvals:** retrain the risk model and forecaster from reviewed cases and approver decisions, with MLflow comparing each new model against the one in use before it is promoted.
2. **Drift monitoring:** watch the event stream and model inputs for drift, and alert when the anomaly rate or forecast error moves.
3. **Better retrieval:** a Hugging Face cross-encoder to rerank evidence before the agents read it, scored by the evaluation suite.
4. **A tuned open model:** a small LoRA fine-tune on reviewed investigations, served by vLLM, compared with the base model on the same fixed cases.
5. **Evaluation in the loop:** run the evaluation suite against the real model on a schedule, not only the reference model in CI.
6. **A live cloud environment:** apply the Terraform in one cloud, with a budget alert, once a cloud account is set up for it.

## Try it yourself

These steps run the whole platform on your own computer, with a real AI model, the console in your browser and the Grafana dashboard. They take about 15 minutes the first time.

### 1. Before you start

- Docker Desktop (or Docker Engine with Compose v2), with at least 8 GB of memory for containers. The stack runs 12 containers.
- An OpenAI API key. Each investigation makes up to 24 model calls (`MAX_AGENT_CALLS`) on `gpt-4o-mini`, plus a few embedding calls, which usually costs a few cents.
- Free ports on your computer: 3000, 3001, 4318, 5433, 6333, 6334, 6379, 8001, 8080, 8081, 9090, 9644, 16686 and 19092.

### 2. Add your key and start the stack

```bash
git clone https://github.com/ani27051982/my-projects.git
cd my-projects/e-commerce/commerce-disruption-platform
cp .env.example .env
```

Open `.env` and set two values:

- `OPENAI_API_KEY=` your key.
- `SERVICE_TOKEN=` any long random text, for example the output of `openssl rand -hex 32`.

`.env` is listed in `.gitignore`, so your key stays on your computer. Never put the key in `.env.example` or any other committed file.

```bash
docker compose up -d --build --wait
```

The first build takes several minutes. When the command returns, every service is up. On startup the agent service loads nine sample playbooks into Qdrant for the `demo-retail` tenant. To confirm, open `http://localhost:6333/collections/commerce_knowledge`: `points_count` should be 9. If it is 0, check the key in `.env`, then run `docker compose restart agent-service`.

### 3. Use the console

Open `http://localhost:3000` in your browser. Use `localhost`, not `127.0.0.1`: the sign-in only works on `localhost`.

1. Sign in as `analyst` with the password `local-demo-only`.
2. Press **New case**, choose **Carrier outage**, write a summary such as "Hub 7 closed by flooding; west region orders at risk", and press **Create case**. The case appears in the list.
3. On the case, press **Investigate**. Fill in **Affected SKUs** (for example `SKU-42, SKU-77`), **Region** (`west`), **Signal source** (`carrier`), **Entity** (`hub-7`) and **What was observed** ("Hub closed until Friday"), then press **Run investigation**.
4. After 20 to 60 seconds you see the result:
   - the risk level and how many AI calls were used
   - recovery options, each with its simulated effect (orders protected, delay before and after, estimated cost, marked as synthetic data)
   - the **Agent conversation**: the supervisor's plan, each specialist's finding, any questions and answers between agents, the reviewer's verdicts and any revision

   If the result says there is not enough evidence, the agents found nothing they could cite. Try a summary that mentions stock, carriers or customers, which the sample playbooks cover.
5. Open a private browser window, go to `http://localhost:3000` and sign in as `approver` with the same password. A private window keeps the analyst's session separate.
6. On the case, press **Decide**. Choose **Approve**, a **Recovery action**, an **Estimated cost** (for example the simulated cost of an option) and a **Reason**, then press **Record decision**.
   - Up to 2,500 is accepted, and you see the decision with its policy version.
   - Above 2,500 is refused, and the screen lists the policy rule that failed.
   - The analyst cannot decide a case they created; only a different person can.
7. Press **Timeline** on a case to see the events behind it. A case you created by hand has none.

### 4. Send a Kafka event (optional)

```bash
docker compose exec -T kafka rpk topic produce commerce.operational-events <<'EVENT'
{"schemaVersion":1,"eventId":"try-1","tenantId":"demo-retail","source":"supplier","disruptionType":"supplier_delay","entityId":"supplier-7","summary":"Supplier 7 shipment delayed two days","occurredAt":"REPLACE-WITH-CURRENT-UTC-TIME","correlationKey":"supplier-7"}
EVENT
```

Replace `REPLACE-WITH-CURRENT-UTC-TIME` with the current time, for example from `date -u +%Y-%m-%dT%H:%M:%SZ`; events older than 7 days are refused. Press **Refresh cases**: a new case appears, and its **Timeline** shows the event with its ML triage: an urgency tag, a warning if the text reads like another disruption type, and an **unusual** tag when the anomaly model flags it. Sending the same event again does not create a second case.

### 5. Look at Grafana and Jaeger

- **Grafana:** `http://localhost:3001`, dashboard **Commerce** › **Commerce Disruption Platform**. You can view it without signing in; the admin password is `admin-local-only`. Run a few cases and investigations first, because metrics arrive about every 15 seconds and the panels show rates over the last 5 minutes to 1 hour.
- **Jaeger:** `http://localhost:16686`, choose the service `commerce-api` or `commerce-agent-service` and press **Find Traces** to see each request, including the investigation's call from the Java API to the agent service.
- **Prometheus:** `http://localhost:9090` if you want to query the raw metrics.

### 6. Try the open models and MLflow (optional)

To run without OpenAI, serve an open model with [vLLM](https://docs.vllm.ai) on a machine with a GPU, then set these in `.env` and rebuild with the Hugging Face libraries:

```bash
# .env
LLM_PROVIDER=vllm
VLLM_BASE_URL=http://<your-vllm-host>:8000/v1
LLM_MODEL=Qwen/Qwen2.5-7B-Instruct
EMBEDDING_PROVIDER=huggingface
EMBEDDING_DIMENSION=384
TRIAGE_PROVIDER=huggingface
```

```bash
docker compose down -v      # the vector size changes from 1536 to 384, so start with empty storage
INSTALL_ML=true docker compose up -d --build --wait
```

To track the models, start MLflow with `docker compose --profile ml up -d mlflow`, open `http://localhost:5050`, and train and register the risk model:

```bash
cd services/agents
pip install -r requirements.txt -r requirements-ml.txt --extra-index-url https://download.pytorch.org/whl/cpu
python -m app.training.train_risk --tracking-uri http://localhost:5050 --register
python -m app.evaluation --model reference --min-score 0.9 --report eval-report.json
```

### 7. Stop and clean up

```bash
docker compose down        # stop, keep the data
docker compose down -v     # stop and delete cases, evidence and checkpoints
```

All passwords above are local demo values from [the realm file](infra/keycloak/commerce-realm.json) and [Docker Compose](docker-compose.yml). Change them before using the stack anywhere shared.

## Run locally

### Prerequisites

- Docker Compose
- Python 3.12, Java 21, Maven 3.9+, and Node.js 22 for running individual services outside containers
- An OpenAI-compatible API key for the current model and embedding adapter

Copy `.env.example` to `.env`; set a long random `SERVICE_TOKEN` and your model API key. The sample credentials in the Keycloak realm are for local development only.

The local realm puts every user in one demo tenant (`demo-retail`) through a `tenant_id` token claim, and adds the realm roles the API checks. Sign in as `analyst` to create and investigate cases and upload knowledge documents, and as `approver` to record a decision; both use the local password in [the realm file](infra/keycloak/commerce-realm.json).

Keycloak is reached at `http://localhost:8081` from the browser. Its sign-in cookies are marked Secure, and browsers accept those over plain HTTP only from `localhost`. The Java API checks that tokens were issued by that address, but fetches Keycloak's signing keys over the Compose network.

To check the running stack end to end, run `python3 infra/e2e/check_platform.py --keycloak http://localhost:8081 --api http://localhost:8080`. It signs in as both demo users the way the console does, checks the token claims, and calls the API with the real tokens, including idempotency and policy checks. CI runs it against Docker Compose on every change, together with a Kafka event, the dead-letter topic and the telemetry pipeline.

```bash
docker compose up --build
```

The console is at `http://localhost:3000`, Java API at `http://localhost:8080`, Python agent service at `http://localhost:8001`, and Keycloak at `http://localhost:8081`. Grafana is at `http://localhost:3001` (dashboard "Commerce Disruption Platform"), Jaeger at `http://localhost:16686` and Prometheus at `http://localhost:9090`.

To send an event yourself: `docker compose exec -T kafka rpk topic produce commerce.operational-events`, then paste one event per line. Liveness endpoints are available at `/actuator/health/liveness` (Java) and `/health/live` (Python). The seeded Keycloak analyst user can create/investigate cases; the separate approver account can record a decision.

### Python tests and coverage

```bash
cd services/agents  # needs Python 3.12
python -m pip install -r requirements-dev.txt
ruff format --check app tests
ruff check app tests
pytest
```

### Java tests and coverage

```bash
cd services/api-java
mvn --batch-mode verify
```

### React install, test, and run

```bash
cd frontend
npm ci
npm run coverage
npm run dev   # serves on http://localhost:3000
```

For an optimized frontend build, run `npm run build`. Vite reads the API and OIDC URLs from `frontend/.env`; use `frontend/.env.example` as a template. The console uses OIDC Authorization Code flow with PKCE and keeps bearer tokens in the Keycloak client runtime.

## CI and coverage

The [commerce-disruption-platform workflow](../../.github/workflows/commerce-disruption-platform.yml) runs on every change to this folder. Each of the three parts has its own 90% line-coverage gate, and CI fails below it:

- **Python:** pytest-cov over `app/`.
- **Java:** JaCoCo over the whole API. Only `CommerceApiApplication`, which just starts Spring Boot, is left out. An application test starts the full Spring context against an embedded PostgreSQL, so migrations, JPA mappings, security and CORS are checked together.
- **Frontend:** Vitest with V8 coverage. Only `main.tsx`, which just mounts the app, is left out.
- **Platform end to end:** CI starts the Docker Compose stack, signs in as the demo analyst and approver with the console's PKCE flow, creates a case twice with one `Idempotency-Key`, checks a policy refusal and an approval, sends Kafka events (one twice, one invalid) and checks the case, its timeline, the event's ML triage and anomaly score, and the dead-letter topic, then confirms traces reached Jaeger and metrics reached Prometheus. CI has no model key, so it does not run a real AI investigation.
- **Kubernetes:** CI installs the Helm chart in a kind cluster and checks that the API reports ready. It also renders the chart with the AWS, Azure and GCP values, with and without vLLM, and validates every manifest with kubeconform.
- **AI/ML:** the agent evaluation suite must score at least 0.9 with no safety failure. A separate job installs CPU torch and runs the real Hugging Face models (MiniLM embeddings and zero-shot triage), cross-checks the SHAP values against the `shap` library, and trains and registers the models in MLflow.
- **Terraform:** for each cloud, `terraform fmt`, `init` without a backend and `validate`. CI has no cloud credentials and never runs `plan` or `apply`.

After each passing run on `main`, CI writes the measured figures to the repository's `badges` branch, and the coverage badges above read them from there. No figure is typed into this README.

## Safety boundary

The project uses synthetic operational data and sandbox-only recommendations. No production commerce credential or live action connector belongs here. Distinct maker and checker identities are required before a decision can be recorded, and every recommendation is marked as needing human approval.

## License

[MIT](../../LICENSE) © Animesh Kumar Dubey

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
