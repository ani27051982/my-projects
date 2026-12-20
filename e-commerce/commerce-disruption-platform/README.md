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
- **Local platform:** [Docker Compose](docker-compose.yml), [local Keycloak realm](infra/keycloak/commerce-realm.json)

## Architecture documentation

- [Business problem and product scope](docs/01-business-problem.md)
- [Technology choices and rationale](docs/02-technology-stack.md)
- [HLD](docs/03-hld.md)
- [LLD](docs/04-lld.md)
- [Development, testing, and deployment](docs/05-delivery-and-deployment.md)
- [Agent collaboration](docs/06-agent-collaboration.md)
- Diagrams: [HLD](docs/architecture/hld.png), [components](docs/architecture/lld-components.png), [sign-in, investigation and approval sequence](docs/architecture/lld-investigation-sequence.png), [agent conversation](docs/architecture/lld-agent-conversation.png), [data model](docs/architecture/lld-data-model.png)

## Technology stack

Java 21 and Spring Boot 4.2 for authenticated commerce APIs, tenant enforcement, cases, and maker-checker approval decisions. Python 3.12, scikit-learn, FastAPI, and LangGraph handle risk scoring, retrieval-augmented evidence, and the agent workflow. React and TypeScript provide the operations console. PostgreSQL stores cases, decisions, and durable workflow checkpoints; Qdrant stores tenant-filtered vector evidence; Keycloak issues OIDC tokens. Docker Compose runs the whole platform locally.

## How the agents work together

The [agent workflow](services/agents/app/graph.py) is one LangGraph graph with a shared message board that every agent reads and writes:

1. **Supervisor (AI):** reads the case and decides which specialists to brief.
2. **Specialists (AI, in parallel):** inventory, fulfillment and customer impact each search their own tenant-scoped evidence, post a cited finding, and may ask another specialist a question by name.
3. **Discussion:** the supervisor reads the board, adds its own follow-up questions if needed, and sends each open question to the agent it names. That agent answers with its evidence, and may ask something back.
4. **Reviewer (AI):** checks every finding against its cited evidence and can send a weak one back for one revision.
5. **Synthesizer (AI):** writes up to five recovery options from the whole conversation. Each one needs human approval.

Specialists can call two read-only tools: a further evidence search and the risk scoring model. Hard limits make every run end: at most 2 rounds of questions, 1 revision round, and a cap on AI calls (`MAX_AGENT_CALLS`, 24 by default). Questions to unknown agents are refused, and any finding, answer or option that cites evidence nobody retrieved is dropped. The API returns the whole conversation, and the console shows it beside the case.

See [Agent collaboration](docs/06-agent-collaboration.md) for the message format, routing rules and limits.

## Implemented now and planned

The [design documents](docs/) describe the full target platform. This is what the code does today:

| Area | Implemented now | Planned |
|---|---|---|
| Java API | Case create, list and get; investigation hand-off to the agent service; maker-checker approval with one decision per case; tenant taken only from the signed token; role checks; CORS for the console | Event intake, idempotency keys, deterministic policy checks before approval |
| Agent service | Agents that talk to each other: AI supervisor, three specialists (inventory, fulfillment, customer impact), reviewer and synthesizer on a shared message board, with read-only tools and hard limits; risk scoring model; Qdrant ingestion and tenant-filtered retrieval | Simulation service for recovery options |
| Console | OIDC sign-in with PKCE, the tenant's case list, and an investigation panel that shows the agents' conversation and the options awaiting approval | Case creation and approval screens |
| Infrastructure | Docker Compose with PostgreSQL, Qdrant, Keycloak and all three services | Kafka consumers and dead-letter topics, Redis idempotency and caching, OpenTelemetry, Kubernetes and Helm |

Redis and Redpanda (Kafka-compatible) are already in Docker Compose so the planned features have somewhere to run, but no service uses them yet.

## Run locally

### Prerequisites

- Docker Compose
- Python 3.12, Java 21, Maven 3.9+, and Node.js 22 for running individual services outside containers
- An OpenAI-compatible API key for the current model and embedding adapter

Copy `.env.example` to `.env`; set a long random `SERVICE_TOKEN` and your model API key. The sample credentials in the Keycloak realm are for local development only.

The local realm puts every user in one demo tenant (`demo-retail`) through a `tenant_id` token claim, and adds the realm roles the API checks. Sign in as `analyst` to create and investigate cases, and as `approver` to record a decision; both use the local password in [the realm file](infra/keycloak/commerce-realm.json).

Keycloak is reached at `http://localhost:8081` from the browser. Its sign-in cookies are marked Secure, and browsers accept those over plain HTTP only from `localhost`. The Java API checks that tokens were issued by that address, but fetches Keycloak's signing keys over the Compose network.

To check the sign-in end to end against the running stack, run `python3 infra/e2e/check_sign_in.py --keycloak http://localhost:8081 --api http://localhost:8080`. It signs in as both demo users the way the console does, checks the token claims, and calls the API with the real tokens. CI runs the same check against Docker Compose on every change.

```bash
docker compose up --build
```

The console is at `http://localhost:3000`, Java API at `http://localhost:8080`, Python agent service at `http://localhost:8001`, and Keycloak at `http://localhost:8081`. Liveness endpoints are available at `/actuator/health/liveness` (Java) and `/health/live` (Python). The seeded Keycloak analyst user can create/investigate cases; the separate approver account can record a decision.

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
- **Sign-in end to end:** CI starts PostgreSQL, Keycloak and the Java API with Docker Compose, signs in as the demo analyst and approver with the console's PKCE flow, and runs a case and an approval through the API with those tokens.

After each passing run on `main`, CI writes the measured figures to the repository's `badges` branch, and the coverage badges above read them from there. No figure is typed into this README.

## Safety boundary

The project uses synthetic operational data and sandbox-only recommendations. No production commerce credential or live action connector belongs here. Distinct maker and checker identities are required before a decision can be recorded, and every recommendation is marked as needing human approval.

## License

[MIT](../../LICENSE) © Animesh Kumar Dubey

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
