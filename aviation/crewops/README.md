<!-- Author: Animesh Kumar Dubey -->

# CrewOps: crew disruption forecasting and legal recovery

[![CI](https://github.com/ani27051982/my-projects/actions/workflows/crewops.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/crewops.yml)
[![Java coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/crewops-java.json)](https://github.com/ani27051982/my-projects/actions/workflows/crewops.yml)
[![Python coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/crewops-python.json)](https://github.com/ani27051982/my-projects/actions/workflows/crewops.yml)
[![Frontend coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/crewops-frontend.json)](https://github.com/ani27051982/my-projects/actions/workflows/crewops.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](../../LICENSE)

CrewOps sees a late flight coming, works out which crews it will push past a legal duty limit, and offers a controller up to three legal ways to fix the roster. A person approves. The roster changes only after a second, independent legality check.

All data is public or simulated. No real crew or airline data is used, and nothing is deployed to any cloud.

## The business problem

One late flight at a hub rarely stays one delay. The aircraft flies its next leg late. The crew on it runs short of legal duty time. A crew waiting for that aircraft misses its connection. By evening dozens of flights are late or cancelled.

Control centres usually see this chain only as it happens, and fix it by phone and spreadsheet. By then the cheap fixes, such as a reserve crew or a simple swap, are often gone. Duty-time rules like FAA Part 117 make manual fixes slow and easy to get wrong.

## What it does

1. **Feeds come in.** ingest-service replays a flight day as live events and polls weather and NOTAM sources, each behind a rate limit and a breaker.
2. **The network becomes a graph.** Every 15 minutes graph-builder links legs by aircraft and airport-hour and writes a snapshot.
3. **Delays are forecast.** delay-forecaster gives p10, p50 and p90 departure delay 2, 4 and 6 hours ahead, from the trained model named in `MODEL_URI`. Without one, as in the local stack, the propagation baseline answers.
4. **Risk is simulated.** risk-engine runs 2,000 Monte Carlo paths and gives each crew a chance of breaking a duty limit or missing a connection.
5. **Plans are solved.** recovery-solver uses OR-Tools CP-SAT to find up to three legal plans within 60 seconds.
6. **A person decides.** The controller compares plans in the console and approves or rejects one. A different person must approve rule-set and model changes.
7. **The roster changes once.** roster-service runs the Java legality guard again, applies the change in one transaction and tells the crews.
8. **Text is read and written carefully.** A language model reads NOTAMs and writes shift briefings. Code checks every field and number. Anything unsure goes to a person.

## Results

All numbers come from runs on the build machine. Full detail is in the [model card](ml/MODEL_CARD.md) and [`ml/results`](ml/results).

**Delay forecast.** Data: nycflights13 (all 2013 New York departures, CC0). Test months Nov–Dec 2013, never used for any choice. Pinball loss is the mean over p10, p50 and p90, in minutes; lower is better.

| Model | Pinball loss | p50 error (min) | 80% interval coverage |
|---|---|---|---|
| **Graph neural network** | **5.266** | **14.49** | 79.0% |
| Gradient boosting | 5.274 | 14.50 | 79.7% |
| Propagation baseline | 6.464 | 16.30 | 80.7% |

- The graph model clearly beats propagation: −1.20 minutes (95% interval −1.38 to −1.05).
- Against gradient boosting it is a **tie**: −0.008 minutes (95% interval −0.043 to +0.028). Treat the two as equal on this data.
- The promotion gate passed. The data has only New York departures, so the graph sees little of each aircraft's day.

**Risk.** 20 simulated days. Brier score, lower is better.

| Risk | Monte Carlo | Propagation baseline |
|---|---|---|
| Duty breach | **0.01452** | 0.02089 |
| Missed connection | **0.00893** | 0.00991 |

The forecasts behind this test are a stand-in from the simulator, not the graph model.

**Solver.** A simulated thunderstorm at ATL: two problems, the largest cluster (16 crews at risk) and every at-risk crew at ATL (22). CP-SAT returned 3 plans for each, proven optimal, in 0.68 to 0.74 seconds ([solver timing](ml/results/solver-timing.json)). Optimal means the cheapest legal plan, not a comfortable one: the best plans cost about 11,100 and 13,500 cost units, and in only 24% and 8% of the simulated delay paths does no crew of the plan break a limit or miss a connection (robustness 0.24 and 0.08).

**NOTAM reading.** Measured only with a rule-based stand-in on 300 synthetic NOTAMs: 100% of fields right, 33.3% sent to review (26.3% because the NOTAM limits the hours of each day, which the event cannot hold; the rest because the end time is an estimate). This is **not** a language model, and the score says nothing about one. No real model has run anywhere yet.

**Tests.**

| Part | Tests | Line coverage |
|---|---|---|
| Java (5 modules) | 315, 0 failures | 100% in every module (crewops-common, roster-service, crew-ops-api, notification-service, api-gateway) |
| Python 3.13 | 596 passed, plus the real-LLM test that runs in CI only | 100% line coverage in every package; 99.91% with branches |
| Console | 62 | 99.8%; production build OK |

Every part fails CI below 99% line coverage.

The Toxiproxy failure tests ran for real here: 8 in Java and 5 in Python, with `shopify/toxiproxy:2.1.4`.

## Architecture

Every diagram is drawn from what was built. Every layer is joined to the layer above and below it.

### High-level design

**HLD-1. Architecture.** One public entry, Python predicts and solves, Java changes rosters only after a second legality check.

![HLD-1 Architecture](docs/architecture/diagrams/CrewOps-HLD-1-Architecture.png)

**HLD-2. Data flow.** One cycle from flight events to plans on the controller's screen, and from an approval to the changed roster.

![HLD-2 Data flow](docs/architecture/diagrams/CrewOps-HLD-2-Data-flow.png)

**HLD-3. Databases.** What PostgreSQL, MongoDB, Redis and the lake each hold.

![HLD-3 Databases](docs/architecture/diagrams/CrewOps-HLD-3-Databases.png)

**HLD-4. Cache strategy.** Who writes and reads each Redis key, and what happens when Redis is down.

![HLD-4 Cache strategy](docs/architecture/diagrams/CrewOps-HLD-4-Cache-strategy.png)

**HLD-5. Kubernetes.** The Helm chart: Gateway API way in, pods, GPU pool at zero, optional add-ons.

![HLD-5 Kubernetes](docs/architecture/diagrams/CrewOps-HLD-5-Kubernetes.png)

**HLD-6. AWS deployment.** The recommended cloud layout. Validated, never applied.

![HLD-6 AWS deployment](docs/architecture/diagrams/CrewOps-HLD-6-AWS-deployment.png)

**HLD-7. ML pipeline.** Data, training and the promotion gate.

![HLD-7 ML pipeline](docs/architecture/diagrams/CrewOps-HLD-7-ML-pipeline.png)

**HLD-8. Checks and logs.** CI tests, scans, load and failure tests; logs, metrics, traces and alerts.

![HLD-8 Checks and logs](docs/architecture/diagrams/CrewOps-HLD-8-Checks-and-logs.png)

### Low-level design

**LLD-1. Java services.** Gateway, ops API, roster-service and notification-service classes.

![LLD-1 Java services](docs/architecture/diagrams/CrewOps-LLD-1-Java-services.png)

**LLD-2. Python prediction and solving.** Graph, forecast, risk and solver modules, and the shared guards.

![LLD-2 Python prediction and solver](docs/architecture/diagrams/CrewOps-LLD-2-Python-prediction-and-solver.png)

**LLD-3. LLM services.** NOTAM and briefing modules and the model backends.

![LLD-3 LLM services](docs/architecture/diagrams/CrewOps-LLD-3-LLM-services.png)

**LLD-4. PostgreSQL tables.** The three schemas, their tables and the two outboxes.

![LLD-4 PostgreSQL tables](docs/architecture/diagrams/CrewOps-LLD-4-PostgreSQL-tables.png)

**LLD-5. Crew recovery flow.** From a risk to an approved or rejected plan.

![LLD-5 Crew recovery flow](docs/architecture/diagrams/CrewOps-LLD-5-Crew-recovery-flow.png)

**LLD-6. NOTAM flow.** From NOTAM text to a checked restriction or a person's review.

![LLD-6 NOTAM flow](docs/architecture/diagrams/CrewOps-LLD-6-Pilot-notice-flow.png)

**LLD-7. Model promotion flow.** Nightly training to a champion model, only with two people.

![LLD-7 Model promotion flow](docs/architecture/diagrams/CrewOps-LLD-7-Model-promotion-flow.png)

**LLD-8. Resilience and failures.** Where each breaker, bulkhead, retry and timeout sits, and its fallback.

![LLD-8 Resilience and failures](docs/architecture/diagrams/CrewOps-LLD-8-Resilience-and-failures.png)

## Services

| Service | Language | Port | What it does |
|---|---|---|---|
| api-gateway | Java, Spring Cloud Gateway 5.1 | 8080 | The only public API entry: token check, Redis rate limits, breakers, GET retry |
| crew-ops-api | Java | 8081 | Risks, scenarios, approve and reject, four-eyes approvals, audit chain, load shedding, outbox |
| roster-service | Java | 8082 | Sandbox roster and the legality guard; internal only |
| notification-service | Java | 8083 | Crew messages, acknowledgements, the live WebSocket feed |
| ingest-service | Python | 8090 | Replays a day; polls METAR and NOTAM sources |
| delay-forecaster | Python | 8091 | Consumes `network.snapshot.v1`, publishes p10, p50, p90 departure delay on `delay.forecast.v1`; `POST /forecast` too |
| risk-engine | Python | 8092 | Consumes `delay.forecast.v1` (a burst makes one run): Monte Carlo breach chances, `risk.items.v1` and the Redis risk board |
| recovery-solver | Python | 8093 | Consumes `recovery.requested.v1`, publishes CP-SAT plans on `recovery.options.v1`; `POST /solve` too |
| notam-service | Python | 8094 | Consumes `notam.raw.v1`: parsing, checks, `notam.parsed.v1` and the review queue |
| briefing-service | Python | 8095 | Consumes risk, plan, NOTAM and weather events; one shift briefing per burst, grounding-checked |
| graph-builder | Python | 8096 | Consumes flight status and weather; a graph snapshot every 15 minutes on `network.snapshot.v1` |
| ml-pipeline | Python | job | Train, tune, calibrate, backtest, gate, register in MLflow |
| ops-console | React 19, deck.gl | 5173 | Network map, risk board, plans, NOTAM review, briefings |

Java is Java 25 with Spring Boot 4.2.1 and Resilience4j 2.4.0. Python is 3.13 with FastAPI, PyTorch 2.15, PyTorch Geometric 2.8 and OR-Tools 9.15. Stores: PostgreSQL 17, MongoDB 8, Redis, Kafka (Redpanda on a laptop), MinIO or S3, MLflow.

## Run it locally

You need Docker with Compose. From this folder:

```bash
cd deploy/compose
cp .env.example .env                                   # throwaway development passwords
docker compose up -d --build                           # stores, Keycloak, observability, services, gateway, console
docker compose exec ingest-service crewops roster seed # roster-service gets the simulated airline's roster
docker compose --profile replay run --rm replay-day    # plays one simulated storm day at 10x speed
```

From the replay on, every step runs on Kafka: graph-builder snapshots the feed, delay-forecaster forecasts each
snapshot, risk-engine scores the forecasts, crew-ops-api opens a scenario for each cluster at risk, recovery-solver
answers it with plans, and briefing-service writes the shift briefing. The seed gives roster-service the same
crews, pairings, assignments and last 28 days of duty that the risk engine and the solver plan with, so an approved plan applies.

Without building images, `tests/e2e/run_local.sh` runs the infrastructure in Compose and every service as a host
process, replays the day and runs the end-to-end check (the last run is in
[`tests/e2e/last-local-run.txt`](tests/e2e/last-local-run.txt)).

Open http://localhost:5173 and sign in as `dispatcher-1` (password `CREWOPS_DEV_PASSWORD` in `.env`). Grafana is at http://localhost:3000, Jaeger at http://localhost:16686, Mailpit (alert mail) at http://localhost:8025. The [runbook](docs/runbook.md) lists every address.

Other profiles:

- `--profile chaos`: Toxiproxy between the services and their stores. Start with `COMPOSE_ENV_FILES=.env,chaos.env`, then run `python3 ../../tests/chaos/run_chaos.py`. See [tests/chaos](tests/chaos/README.md).
- `--profile gpu`: vLLM with Qwen2.5-0.5B-Instruct. Needs an NVIDIA GPU.
- `--profile airflow`: the orchestrator with the DAGs in [`orchestration/dags`](orchestration/dags), paused until you switch them on.

**Console only, no backend (demo mode):**

```bash
cd frontend && npm ci && npm run dev     # starts in demo mode on made-up data
```

## Tests and coverage

```bash
# Java: unit, property, ArchUnit and Testcontainers tests, Toxiproxy failure tests, 99% gate per module
cd services/java && mvn -B verify

# Python: everything except the real-LLM test; failure tests need Docker
cd services/python
python -m pip install -e '.[dev,mlops]' --extra-index-url https://download.pytorch.org/whl/cpu
pytest -m "not real_llm" --cov=crewops    # fails under 99%
pytest -m failure

# Console
cd frontend && npm ci && npm run lint && npm test && npm run build

# With the Compose stack running
python3 tests/e2e/replay_day.py     # a storm day end to end through the gateway
tests/e2e/run_local.sh              # the same with the services as host processes (no image builds)
k6 run tests/load/crewops.js        # load smoke; PROFILE=normal, peak or soak for longer runs
```

## Resilience, checks and logs

**Resilience** (diagram LLD-8):

- **The gateway** has a breaker per service, and one of their own for decisions and for reading a NOTAM. A failure answers `503 {"status":"DEGRADED"}` with `Retry-After`. Only GET is retried.
- **Rate limits** are per user in Redis, with the IETF RateLimit headers. If Redis fails, requests pass and a metric counts them.
- **Load shedding** in crew-ops-api, risk-engine and recovery-solver drops cheap reads first, with 429. Approvals and solves are never shed.
- **crew-ops-api → roster-service** uses retry, breaker, time limit and bulkhead. The option id is the idempotency key, so a retry cannot change the roster twice.
- **Outboxes** in crew-ops-api and roster-service keep events in PostgreSQL until Kafka takes them.
- **Python breakers** guard the LLM, Redis, MongoDB, the model registry and the weather and NOTAM sources. Each has a fallback: review queue, template, stale board, propagation baseline.
- **No saga.** Applying a plan is one local transaction in roster-service. Nothing after it needs undoing. The reasoning is in [services/java/README.md](services/java/README.md#resilience-patterns).

**Checks** (diagram HLD-8): Syft lists every image's contents and Grype fails on a high or critical finding with a fix. The source dependencies get the same scan, the console gets `npm audit`, and gitleaks looks for secrets. k6 runs the load smoke, Toxiproxy cuts one dependency at a time, kind installs the chart, and Terraform is validated for three clouds.

**Logs and alerts:** every service logs one JSON line per event with `trace_id` and `correlation_id`. Logs go over OTLP to the OpenTelemetry Collector and on to Loki. Metrics go to Prometheus, traces to Jaeger. Prometheus and Loki rules alert through Alertmanager to Mailpit and a webhook. See the [runbook](docs/runbook.md#alerts).

## Patterns added and left out

| Added | Why |
|---|---|
| Kubernetes Gateway API in place of Ingress | Community Ingress NGINX stopped getting fixes in March 2026. Ingress stays as a fallback, off |
| Spring Cloud Gateway with Resilience4j | One checked entry. Spring Framework 7 has retry and limits but no circuit breaker |
| Prioritised load shedding | Under overload a read can wait; an approval must not |
| Outbox in crew-ops-api | A Kafka send followed by a failed commit could announce a rule set nobody approved |
| IETF RateLimit and Idempotency-Key headers | Cheap to send, and clients can act on them. Both are drafts, so the names may change |
| Workload identity through Keycloak 26.6 or later | crew-ops-api can prove who it is with its Kubernetes token; no shared secret in a cluster. Off by default, and not in Docker Compose, which runs Keycloak 26.4 |
| Grype and Syft in place of Trivy | Trivy's releases carried credential-stealing code in March 2026 |
| Loki through the OpenTelemetry Collector | Promtail reached end of life in March 2026; one collector for logs, metrics and traces |
| OpenTelemetry GenAI spans, version pinned | One trace format for model calls; the conventions are still in development |
| InferencePool, Istio ambient, Chaos Mesh | In the chart as switches, off by default. Useful later, not needed to start |

| Left out | Why |
|---|---|
| Saga or durable execution (DBOS, Temporal) | No multi-step change needs undoing |
| DPoP tokens | No money moves; the legality guard checks every roster change anyway |
| Kafka share groups | Redpanda support is unconfirmed and there is no dead-letter support yet |
| Spring Modulith outbox | Both services already have a tested outbox |
| `@ConcurrencyLimit` for shedding | It caps one method and cannot tell an approval from a read |
| AI gateway (Agent Router) | One model behind one client; it earns its place with several providers |
| A2A, MCP, LangGraph | No agent calls another agent or a tool; each model call is one checked request |

The LLM review against the OWASP Top 10 for agentic applications is in [llm-safety.md](services/python/docs/llm-safety.md).

## Cloud deployment

AWS is recommended; Azure and Google Cloud use the same Helm chart. Each guide lists the services, the steps and a cost estimate. Nothing has been deployed.

- [AWS](docs/cloud-aws.md) · [Azure](docs/cloud-azure.md) · [Google Cloud](docs/cloud-gcp.md)
- Terraform: [`deploy/terraform`](deploy/terraform) · Helm: [`deploy/helm/crewops`](deploy/helm/crewops)

## Data and licences

| Data | Licence | Use |
|---|---|---|
| nycflights13 (2013 NYC departures and weather) | CC0 | Training and the backtest |
| BTS on-time performance | US public data | Loader, run on a real month weekly in CI |
| Aviation Weather Center API | US government service | Live METAR in the demo |
| airportsdata | MIT | Airport codes, time zones, coordinates |
| 14 CFR Part 117 | US regulation | The first duty-rule set, simplified |
| Crews, pairings, the simulated airline, 300 NOTAMs | Ours, synthetic | Risk, solver, NOTAM tests |
| Qwen2.5 Instruct models | Apache 2.0 | The LLM when one is switched on |

## Limits and what was not run

- **The graph model ties gradient boosting** on this data. Only New York departures are in it, so most signal is tabular.
- **Risk and solver run on the simulated airline,** not a real roster. The risk test used simulator forecasts.
- **No language model has run.** NOTAM numbers come from a rule-based stand-in. The real small model runs only in the weekly CI job.
- **Every service consumes its topics.** delay-forecaster, risk-engine, recovery-solver, notam-service and briefing-service share their work in a consumer group named after the service (KEDA scales risk-engine and recovery-solver on theirs), commit after the result is confirmed on Kafka and send poison messages to `<topic>.dlq`. graph-builder and the state feeds read from the start in a group per replica; what they cannot read is logged and counted. The HTTP endpoints (`POST /forecast`, `/runs`, `/solve`, `/notams/parse`, `/briefings`) stay for tests and manual runs.
- **The roster is the simulated airline's.** `crewops roster seed` writes it into roster-service; risk-engine and recovery-solver follow approved changes on `roster.changed.v1`. A plan that changes nothing ("every crew stays legal") cannot be approved yet: roster-service needs at least one change.
- **Run on the build machine:** all tests above, the Toxiproxy failure tests, Compose config for every profile, the infrastructure and logging containers healthy, a log line found in Loki by `trace_id`, a test alert delivered to Mailpit, and the end to end check with the infrastructure in Compose and all eleven services as host processes (`tests/e2e/run_local.sh`): replay, snapshots, forecasts, risk items, a scenario with plans, an approval through the gateway, `roster.changed.v1`, the change in roster-service's tables, a parsed NOTAM and a briefing. The k6 smoke ran against the same processes: every limit held.
- **CI only, not run here:** the kind install, the Grype and Syft scans, gitleaks, full-stack chaos, the end to end check on the service images, image builds.
- **An approved rule change reaches roster-service only.** risk-engine and recovery-solver plan with `rules/part117.json` from their image; roster-service checks every plan with the approved rules before it is applied.
- **Nothing is deployed** to any cloud, and no GPU was used. The [cloud guides](docs) say for each cloud what was tried without one and what was not.

## Find your way

```text
services/java/       api-gateway, crew-ops-api, roster-service, notification-service, crewops-common
services/python/     ingest, graph, forecaster, risk, solver, notam, briefing, ml
frontend/            React console
contracts/           event schemas, tables, Redis keys, roster API, live feed
rules/               Part 117 rule set and shared fixtures
ml/                  model card and results
orchestration/       Airflow DAGs
deploy/              Compose, Helm, Terraform, security scan settings
tests/               end to end, load (k6), failure (Toxiproxy)
docs/                design, runbook, cloud guides, diagrams
```

Read on: [design](docs/architecture/design.md) · [runbook](docs/runbook.md) · [Java services](services/java/README.md) · [contracts](contracts/README.md) · [model card](ml/MODEL_CARD.md)

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
