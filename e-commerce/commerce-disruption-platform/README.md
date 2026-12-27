<!-- Author: Animesh Kumar Dubey -->

# Commerce Disruption Intelligence & Recovery Platform

[![CI](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Python coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-python.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Java coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-java.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Gateway coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-gateway.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![Console coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/commerce-disruption-platform-frontend.json)](https://github.com/ani27051982/my-projects/actions/workflows/commerce-disruption-platform.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](../../LICENSE)

An e-commerce operations platform that detects order and fulfillment disruptions, predicts customer and inventory impact, gathers policy-grounded evidence, and presents recovery options for a person to approve. Its AI agents investigate together: a supervisor briefs specialists, the specialists question and answer each other on a shared board, a reviewer challenges weak findings, and a synthesizer proposes recovery options. The agents only read and recommend; they never change orders, inventory, refunds, or shipments.

![High-level design](docs/architecture/hld.png)

## Code by language

- **Java API gateway:** [source and tests](services/gateway-java/src), [routes, limits and breaker](services/gateway-java/src/main/resources/application.yml)
- **Java business API:** [source and tests](services/api-java/src), [Maven build](services/api-java/pom.xml), [container](services/api-java/Dockerfile)
- **Python AI/ML:** [application source](services/agents/app), [tests](services/agents/tests), [container](services/agents/Dockerfile). One image runs the agent service, the investigation worker and the drift monitor
- **React console:** [TypeScript source](frontend/src), [install and run guide](frontend/README.md), [container](frontend/Dockerfile)
- **Local platform:** [Docker Compose](docker-compose.yml), [local Keycloak realm](infra/keycloak/commerce-realm.json), [observability config](infra/observability/)
- **System tests:** [end-to-end check](infra/e2e/check_platform.py), [load test](infra/load/run_load.py), [failure tests](infra/faults/run_faults.py), [security scan](infra/scan/scan.sh)
- **Kubernetes:** [Helm chart and kind setup](deploy/), with [values for AWS, Azure and GCP](deploy/helm/commerce-platform/)
- **Cloud infrastructure:** [Terraform for AWS, Azure and GCP](deploy/terraform/), [cloud deployment guide](docs/07-cloud-deployment.md)
- **AI/ML:** [event triage](services/agents/app/triage.py), [anomaly detection](services/agents/app/anomaly.py), [forecaster](services/agents/app/forecast.py), [risk model with SHAP](services/agents/app/risk.py), [reranker](services/agents/app/rerank.py), [learning from closed cases](services/agents/app/training/learn.py), [LoRA fine-tuning](services/agents/app/training/lora.py), [drift monitor](services/agents/app/drift_monitor.py), [agent evaluation suite](services/agents/app/evaluation.py) and its [fixed cases](services/agents/evals/cases/)

## Architecture documentation

- [Try it yourself](#try-it-yourself): run it locally, with or without a real AI model
- [Business problem and product scope](docs/01-business-problem.md)
- [Technology choices and rationale](docs/02-technology-stack.md)
- [HLD](docs/03-hld.md)
- [LLD](docs/04-lld.md)
- [Development, testing, and deployment](docs/05-delivery-and-deployment.md)
- [Agent collaboration](docs/06-agent-collaboration.md)
- [Cloud deployment on AWS, Azure and GCP, with recommended managed services](docs/07-cloud-deployment.md)
- Diagrams: [HLD](docs/architecture/hld.png), [components](docs/architecture/lld-components.png), [one investigation](docs/architecture/lld-investigation-sequence.png), [replacing a knowledge document](docs/architecture/lld-knowledge-saga-sequence.png), [event intake](docs/architecture/lld-event-intake-sequence.png), [agent conversation](docs/architecture/lld-agent-conversation.png), [data model](docs/architecture/lld-data-model.png)

## Technology stack

Java 21 and Spring Boot 4.2 for the API gateway (Spring Cloud Gateway) and the commerce API, with Resilience4j for circuit breakers and bulkheads. Python 3.12, FastAPI and LangGraph run the agent workflow and retrieval-augmented evidence. scikit-learn provides the risk model (with exact SHAP explanations), a quantile stockout and delay forecaster, and an IsolationForest that flags unusual events. Hugging Face models give open embeddings, zero-shot event triage and a cross-encoder reranker, and the agents can run on an open model served by vLLM. Envoy AI Gateway holds the model keys, counts tokens and switches between providers. MLflow tracks and registers the models, and an evaluation suite scores the agents on fixed cases. React and TypeScript provide the operations console. PostgreSQL stores cases, decisions, investigations and workflow checkpoints; Qdrant stores tenant-filtered vector evidence; Redis holds idempotency keys and rate limits; Redpanda provides Kafka locally; Keycloak issues OIDC tokens to people and services. OpenTelemetry, Jaeger, Prometheus, Loki, Alertmanager and Grafana cover traces, metrics, logs and alerts. Docker Compose runs the whole platform locally, a Helm chart deploys it to Kubernetes, and Terraform describes the cloud setup for AWS, Azure and GCP.

## How the platform stays up

| Pattern | Where | What it does |
|---|---|---|
| API gateway | [gateway-java](services/gateway-java) | One address for the console and the API. Checks the token before anything else, limits each address, user and company, refuses large bodies, retries reads only, and answers with a clear message when the API is down |
| Authentication twice | Gateway, then each service | The gateway's check never replaces the service's own. Java calls Python with a short-lived token of its own (OAuth2 client credentials), not a shared secret |
| Transactional outbox | [outbox](services/api-java/src/main/java/com/animesh/commerce/outbox) | A change and its message are saved in one transaction, so Kafka being down loses nothing. Messages about one case leave in order |
| Investigations as jobs | Kafka and the [worker](services/agents/app/investigation_worker.py) | The console gets an answer at once and follows the live steps. A worker that dies is replaced by another, which continues from the last checkpoint without paying for finished steps again |
| Circuit breaker, bulkhead, time limit | [agent](services/api-java/src/main/java/com/animesh/commerce/agent) | Separate limits for triage and for the knowledge index, so a slow one cannot use up the other. Events are stored without triage while its breaker is open |
| Saga | [KnowledgeSaga](services/api-java/src/main/java/com/animesh/commerce/knowledge/KnowledgeSaga.java) | A new document version is indexed, switched on, and only then is the old one removed. After eight failed tries in about ten minutes it is undone |
| Second model | [failover](services/agents/app/failover.py) and the AI gateway | When the first model fails, the second one answers |
| Budgets | [budget](services/agents/app/budget.py) | 24 model calls per investigation, 60 seconds per step, and 200,000 tokens per company and hour |

## How the agents work together

The [agent workflow](services/agents/app/graph.py) is one LangGraph graph with a shared message board that every agent reads and writes:

1. **Supervisor (AI):** reads the case and decides which specialists to brief.
2. **Specialists (AI, in parallel):** inventory, fulfillment and customer impact each search their own tenant-scoped evidence, post a cited finding, and may ask another specialist a question by name.
3. **Discussion:** the supervisor reads the board, adds its own follow-up questions if needed, and sends each open question to the agent it names. That agent answers with its evidence, and may ask something back.
4. **Reviewer (AI):** checks every finding against its cited evidence and can send a weak one back for one revision.
5. **Synthesizer (AI):** writes up to five recovery options from the whole conversation. The recovery simulator then attaches each option's estimated effect (orders protected, delay before and after, cost) from a synthetic digital twin. Each option needs human approval.

Specialists can call read-only tools: a further evidence search, the risk scoring model (which explains each score with SHAP contributions), and, for the inventory and fulfillment specialists, the stockout and delay forecaster. Hard limits make every run end: at most 2 rounds of questions, 1 revision round, and a cap on AI calls (`MAX_AGENT_CALLS`, 24 by default). Questions to unknown agents are refused, and any finding, answer or option that cites evidence nobody retrieved is dropped, and so is an option that names no source. The whole conversation is stored with the case, and the console shows it beside the options.

See [Agent collaboration](docs/06-agent-collaboration.md) for the message format, routing rules and limits.

## What is built

Everything in the [design documents](docs/) is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI, but it has never been applied to a real cloud account, because that costs money.

| Area | What it does |
|---|---|
| Gateway | Token check, rate limits per address, user and company, body size limit, breaker and bulkhead, retries for reads, clear fallback answers, health on a port the outside cannot reach |
| Java API | Cases with an optional `Idempotency-Key`, so a repeated request returns the first case instead of a duplicate; case timeline; investigations as jobs with live progress; maker-checker approvals that must pass deterministic policy checks and name the evidence they rest on; outcomes of closed cases; versioned knowledge documents; tenant taken only from the signed token; role checks |
| Event intake | Kafka (Redpanda locally) consumer for versioned operational events: validation, a freshness window, exactly-once handling per event id, correlation into open cases, two retries, then a dead-letter topic; events wait while the database is away |
| Agents | AI supervisor, three specialists, reviewer and synthesizer with read-only tools and hard limits; a recovery simulator that attaches estimated effects to every option; tenant-filtered retrieval with a reranker; sample playbooks loaded at startup |
| Console | OIDC sign-in with PKCE; case list; create a case; investigation panel with live steps, the agents' conversation and simulated options; approval screen with the evidence and policy feedback; outcome of a case; knowledge documents with their state; case timeline |
| Observability | Traces, metrics and logs of every service through one collector, a Grafana dashboard, 13 alert rules that Alertmanager mails (to a local mailbox), and no tokens, keys or e-mail addresses in the logs |
| AI/ML | See the table below |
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
| Reranker | Hugging Face cross-encoder, or word overlap by default | After the vector search | Puts the best evidence first; its gain is measured on labelled questions |
| Agent language model | OpenAI, any OpenAI-compatible provider, or an open model served by vLLM (for example `Qwen/Qwen2.5-7B-Instruct`) | Supervisor, specialists, reviewer and synthesizer | The agents' conversation and recovery options |
| Model tracking | MLflow | The training commands, and the `ml` Compose profile | Metrics, signatures and the model registry |
| Agent evaluation | Own scorer over 8 fixed cases | CI gate on every change, and weekly with a real model when a key is set | Grounding, specialist coverage, valid actions, policy limits, prompt-injection resistance and tenant isolation |

The first versions of the models are trained on seeded synthetic data. With `LLM_PROVIDER=vllm` and `EMBEDDING_PROVIDER=huggingface`, the platform runs without any OpenAI key. The Hugging Face models need the agent image built with `INSTALL_ML=true`.

### Learning from closed cases

When a case is closed, the analyst records what really happened: the hours of delay, whether and when stock ran out, and a note. Together with the investigation and the decision this becomes one training example.

- **Risk model and forecaster:** [`app.training.learn`](services/agents/app/training/learn.py) trains new versions on those examples and compares each with the version in use on the newest closed cases, whose outcomes neither has seen. MLflow marks the new one as the one to serve only when it is better.
- **Language model:** [`app.training.lora`](services/agents/app/training/lora.py) fine-tunes a small open model on recommendations that a person approved and that went well. vLLM serves the base model and the adapter together, and the evaluation suite compares them on the same cases.
- **Drift:** the [drift monitor](services/agents/app/drift_monitor.py) compares recent events, model inputs and forecast errors with what the models were built for, and raises an alert when they move apart.

### Policy checks

An approval must name the recovery action and its estimated cost. The [policy](services/api-java/src/main/resources/application.yml) (`commerce.policy`) lists the allowed actions and a cost limit per tenant, and holding for review may not carry a cost. The `demo-retail` tenant allows all four actions up to 2,500. A failed check returns `422 POLICY_CHECK_FAILED` with the reasons, and the policy version is saved with every approval.

### Operational events

Producers publish JSON to `commerce.operational-events`:

```json
{"schemaVersion": 1, "eventId": "evt-1", "tenantId": "demo-retail", "source": "carrier",
 "disruptionType": "carrier_outage", "entityId": "hub-7", "summary": "Hub 7 closed by flooding",
 "occurredAt": "2026-12-20T05:00:00Z", "correlationKey": "hub-7"}
```

Events with the same `correlationKey` join the same open case; an event id is processed once per tenant. Events that can never succeed go straight to `commerce.operational-events.dlt`, and others go there after two retries. While the database is away an event waits instead.

## Not done

**A live cloud environment.** The Terraform has never been applied. The [cloud deployment guide](docs/07-cloud-deployment.md) has the steps, with a budget alert, for when a cloud account is set up for it.

## Try it yourself

These steps run the whole platform on your own computer. The first start takes about 15 minutes, most of it building images.

### 1. Before you start

- Docker Desktop (or Docker Engine with Compose v2), with at least 8 GB of memory for containers. The stack runs 20 containers.
- Free ports on your computer: 3000, 3001, 8025, 8081, 9090, 9093 and 16686. All but the console's own port are open to your computer only.
- For real AI answers, an OpenAI API key. Without one, a scripted stand-in model answers, so everything else can be tried for free.

### 2. Start the stack

```bash
git clone https://github.com/ani27051982/my-projects.git
cd my-projects/e-commerce/commerce-disruption-platform
docker compose up -d --build --wait
```

To use a real model, first copy `.env.example` to `.env` and set `MODEL_ROUTES=openai` and `OPENAI_API_KEY=` your key. Each investigation makes up to 24 calls on `gpt-4o-mini`, which usually costs a few cents. `.env` is listed in `.gitignore`, so the key stays on your computer, and only the AI gateway gets it.

### 3. Use the console

Open `http://localhost:3000` in your browser. Use `localhost`, not `127.0.0.1`: the sign-in only works on `localhost`.

1. Sign in as `analyst` with the password `local-demo-only`.
2. Press **New case**, choose **Carrier outage**, write a summary such as "Hub 7 closed by flooding; west region orders at risk", and press **Create case**. The case appears in the list.
3. On the case, press **Investigate**. Fill in **Affected SKUs** (for example `SKU-42, SKU-77`), **Region** (`west`), **Signal source** (`carrier`), **Entity** (`hub-7`) and **What was observed** ("Hub closed until Friday"), then press **Run investigation**. The steps appear as the agents finish them; you can close the page and come back.
4. When it is done you see the risk level, the recovery options with their simulated effect, and the whole **Agent conversation**.
5. Open a private browser window, go to `http://localhost:3000` and sign in as `approver` with the same password. A private window keeps the analyst's session separate.
6. On the case, press **Decision**. The evidence is shown beside the form. Choose an action, an estimated cost and a reason, then record the decision. Up to 2,500 is accepted; above that the screen lists the policy rule that failed. The analyst cannot decide a case they created.
7. Back as `analyst`, record the outcome to close the case. From then on it is a training example.
8. Under **Knowledge**, upload a document and watch it go from waiting to in use.

### 4. Send a Kafka event (optional)

```bash
docker compose exec -T kafka rpk topic produce commerce.operational-events <<EVENT
{"schemaVersion":1,"eventId":"try-1","tenantId":"demo-retail","source":"supplier","disruptionType":"supplier_delay","entityId":"supplier-7","summary":"Supplier 7 shipment delayed two days","occurredAt":"$(date -u +%Y-%m-%dT%H:%M:%SZ)","correlationKey":"supplier-7"}
EVENT
```

Press **Refresh cases**: a new case appears, and its **Timeline** shows the event with its triage: an urgency tag, a warning if the text reads like another disruption type, and an **unusual** tag when the anomaly model flags it. Sending the same event again does not create a second case.

### 5. Look inside

- **Grafana** (`http://localhost:3001`): the dashboard **Commerce Disruption Platform**, with the logs at the bottom. No sign-in is needed to look.
- **Jaeger** (`http://localhost:16686`): choose `commerce-gateway` and open a trace of an investigation. It goes from the gateway through the API and Kafka to the worker.
- **Alertmanager** (`http://localhost:9093`) and the local mailbox (`http://localhost:8025`), where alert mails arrive.

To see an alert, stop a service with `docker compose stop investigation-worker`. A mail arrives within about two minutes. `docker compose start investigation-worker` brings it back.

### 6. Open models, learning and MLflow (optional)

To run without OpenAI, serve an open model with [vLLM](https://docs.vllm.ai) on a machine with a GPU, then set these in `.env`:

```bash
LLM_PROVIDER=vllm
VLLM_BASE_URL=http://<your-vllm-host>:8000/v1
LLM_MODEL_NAME=Qwen/Qwen2.5-7B-Instruct
LLM_BACKUP_MODEL_NAME=
INSTALL_ML=true
EMBEDDING_PROVIDER=huggingface
EMBEDDING_MODEL_NAME=sentence-transformers/all-MiniLM-L6-v2
EMBEDDING_DIMENSION=384
TRIAGE_PROVIDER=huggingface
```

```bash
docker compose down -v      # the vector size changes from 1536 to 384, so start with empty storage
docker compose up -d --build --wait
```

To learn from the cases you closed, start MLflow and run the job. It says how many examples it found and whether a new version is better; a handful of cases is too few for a change.

```bash
docker compose --profile ml up -d --build --wait mlflow      # http://localhost:5050
docker compose --profile ml run --rm learn
```

### 7. Stop and clean up

```bash
docker compose down        # stop, keep the data
docker compose down -v     # stop and delete cases, evidence and checkpoints
```

All passwords above are local demo values from [the realm file](infra/keycloak/commerce-realm.json) and [Docker Compose](docker-compose.yml). Change them before using the stack anywhere shared.

## Tests

| Kind | Command | Needs |
|---|---|---|
| Python unit and integration | `cd services/agents && pip install -r requirements-dev.txt -r requirements-ml.txt && pytest` | Python 3.12, Docker (starts Kafka, PostgreSQL and Qdrant) |
| Java API | `cd services/api-java && mvn verify` | Java 21, Maven 3.9 |
| Gateway | `cd services/gateway-java && mvn verify` | Java 21, Maven 3.9, Docker |
| Console | `cd frontend && npm ci && npm run coverage` | Node.js 22 |
| Agent evaluation | `cd services/agents && python -m app.evaluation --model reference --min-score 0.9` | The Python packages above |
| End to end | see below | The running stack |

The system tests use a second Compose file that opens the inner services to your computer:

```bash
export COMPOSE_FILE=docker-compose.yml:docker-compose.test.yml
docker compose up -d --build --wait
python3 infra/e2e/check_platform.py

# Load and failure tests start more investigations than one company may, so lift its two limits.
export COMPOSE_FILE=$COMPOSE_FILE:docker-compose.faults.yml
export LIMIT_INVESTIGATIONS_COST=1 TOKENS_PER_TENANT_HOUR=5000000
docker compose up -d --wait
python3 infra/load/run_load.py people          # 40 people and 50 events a second, then three times that
python3 infra/load/run_load.py investigations  # 30 at once
python3 infra/faults/run_faults.py             # one broken connection or service at a time
```

The [delivery document](docs/05-delivery-and-deployment.md#measured-results) has the measured load and failure results.

## CI and coverage

The [commerce-disruption-platform workflow](../../.github/workflows/commerce-disruption-platform.yml) runs on every change to this folder. Each of the four parts has its own 99% gate on lines and on branches, and CI fails below it. No application code is left out of the count; the console leaves out only its test files.

- **End to end:** CI starts the whole Docker Compose stack and goes through it as the analyst and the approver: sign-in, a case sent twice, an investigation with live steps, policy refusals, a decision, an outcome, a replaced knowledge document, Kafka events, rate limits, one trace through every service, logs without tokens, the dashboard and the alert rules.
- **Load and failure tests** run on `main`.
- **Security:** a software list and a scan of every image. The build fails on a high or critical weakness that has a fix. It runs again every Monday.
- **Kubernetes:** CI installs the whole chart in a kind cluster and runs an investigation in it. It also renders the chart for AWS, Azure and GCP and validates every object with kubeconform.
- **AI/ML:** the agent evaluation suite must score at least 0.9 with no safety failure. A separate job runs the real Hugging Face models on CPU and trains and registers the models in MLflow.
- **Terraform:** for each cloud, `terraform fmt`, `init` without a backend and `validate`. CI has no cloud credentials and never runs `plan` or `apply`.

After each passing run on `main`, CI writes the measured figures to the repository's `badges` branch, and the coverage badges above read them from there. No figure is typed into this README.

## Safety boundary

The project uses synthetic operational data and sandbox-only recommendations. No production commerce credential or live action connector belongs here. Distinct maker and checker identities are required before a decision can be recorded, and every recommendation is marked as needing human approval.

## License

[MIT](../../LICENSE) © Animesh Kumar Dubey

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
