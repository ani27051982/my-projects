<!-- Author: Animesh Kumar Dubey -->

# CrewOps: design (HLD and LLD)

Dec 23, 2026 · @Animesh Kumar

CrewOps predicts how one late flight spreads through aircraft and crew connections, finds crews that will break a duty limit, and proposes legal recovery plans for a controller to approve. It is built on Java 25 and Spring Boot 4.2 for the parts that change rosters, and on Python 3.13 for everything that learns, predicts, simulates, optimises or reads text: 9 of its 13 services are Python, 4 are Java (the API gateway among them), and a React console sits on top.

Folder: `aviation/crewops/` in my-projects. Status: built and tested on 23 December 2026; the measured numbers are under Build results. Nothing is deployed to any cloud.

## Key decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Java | Java 25 (long-term support release, supported to September 2030) | Newest long-term release; virtual threads, records, sealed types and pattern matching keep the roster code small |
| Spring | Spring Boot 4.2.1 with Spring Framework 7, Spring Data MongoDB 5.2, Spring Kafka 4.2 | Newest Boot line; supports Java 17 to 27 |
| Python | Python 3.13 | Every library in this design ships wheels for 3.13 (PyTorch 2.15, PyTorch Geometric 2.8, OR-Tools 9.15, Ray 2.61, NumPy 2.5); OR-Tools and vLLM do not yet cover every newer version |
| Language split | Java owns rosters, approvals, audit and crew messages; Python owns data, ML, simulation, optimisation and LLMs | Money-style correctness where people’s schedules change; the Python ML ecosystem where models live |
| Second legality check | Every roster change is checked twice: by the Python solver’s constraints and by an independent Java legality guard | Two separate implementations of the duty rules catch each other’s bugs; a change is applied only if both agree |
| Databases | PostgreSQL 17 for crews, rosters, rules, flights and decisions; MongoDB 8 for NOTAMs, briefings and LLM call records; Redis for the cache; Kafka for events; object storage for the data lake and models | Strict relations stay relational; free-form, versioned documents go to MongoDB |
| MongoDB | Included, as you asked, and easy to drop | If you drop it, the three collections become JSONB tables in PostgreSQL and nothing else changes |
| Cache | Redis for the live risk board, crew duty totals, parsed NOTAMs and idempotency keys, plus an in-process cache for compiled duty rules | The console and the solver read the same data many times every 15 minutes; rosters and approvals are never served from cache |
| PyTorch version | PyTorch 2.15.0 with PyTorch Geometric 2.8.1, pinned | I tested both on this cloud computer: PyTorch 2.16.0 removed a function PyTorch Geometric 2.8.1 still calls, so it fails at import; 2.15.0 trains a test graph model on CPU. Time series stay in partitioned PostgreSQL, not TimescaleDB, so every cloud’s managed PostgreSQL works |
| Recommended cloud | AWS first, with Azure and Google Cloud also designed | The flight and weather data are US public data, and Amazon MSK, Amazon EKS GPU nodes and MongoDB Atlas on AWS cover every need |
| Cost control | Nothing is deployed to any cloud. Terraform and Helm are only validated in CI, and GPU pools start at zero nodes | No paid GPU or cloud spend without your yes |
| Public entry | api-gateway (Spring Cloud Gateway 5.1.1) behind a Kubernetes Gateway API Gateway and HTTPRoutes; Ingress only as a fallback, off | One place checks the token, the rate limit and the breaker before any service sees a call; community Ingress NGINX stopped getting fixes in March 2026 |
| Resilience | Resilience4j 2.4.0 in Java, a small guard library in Python, transactional outboxes, prioritised load shedding; no saga | Spring Framework 7 has retry and limits but no breaker; applying a plan is one local transaction, so nothing needs compensating |
| Checks | Syft and Grype scans, gitleaks, npm audit, k6 load tests, Toxiproxy failure tests, Helm in kind, Terraform validate | All free, no account; Grype in place of Trivy after Trivy’s March 2026 compromise |
| Logs and alerts | OpenTelemetry Collector, Loki, Prometheus, Jaeger, Alertmanager; Mailpit as the local mailbox | One collector for logs, metrics and traces; every line carries trace\_id and correlation\_id |

## Business problem

One late inbound flight at a hub rarely stays one delay. The aircraft flies its next leg late, the crew on it runs short of legal duty time, a connecting crew misses its aircraft, and by evening dozens of flights are late or cancelled. Operations control centres usually see this chain only as it happens and fix it by phone and spreadsheet, often too late to use a reserve crew or a cheap swap. Duty-time rules, such as FAA Part 117 in the US or the DGCA flight duty time limits in India, make manual recovery slow and easy to get wrong.

CrewOps forecasts delays two to six hours ahead along aircraft rotations and crew connections, turns those forecasts into the chance that each crew breaks a limit or misses a connection, and asks a constraint solver for ranked recovery plans that keep every rule. A controller compares the plans and approves one; the roster changes only after a second legality check, and the crews get a clear message.

**Who uses it:** operations controllers and duty officers (the console), crew schedulers (rosters and approvals), and crews (messages they acknowledge). An ML engineer owns the models, and a rules owner signs off each duty-rule set.

**How we measure success** (on replayed public data, never live flights):

| Measure | Target | How it is checked |
| --- | --- | --- |
| Delay forecast error, p50 at 2, 4 and 6 hours | Lower than both baselines on every horizon | Time-split backtest on months the model never saw |
| Interval coverage, p10 to p90 | 80% plus or minus 5 points | Same backtest, after conformal calibration |
| Breach prediction quality | Brier score better than the propagation baseline | Replayed disruption days with synthetic crews |
| Duty-rule violations in approved plans | Zero | Java legality guard plus property-based tests |
| Recovery solve time | p95 under 60 seconds | Load test on replayed disruption days |
| Breaches and missed connections avoided | Fewer than the do-nothing plan on replayed days | Replay with and without the approved plans |
| Controller time from alert to approval | Shown on the dashboard | Timestamps in the audit trail |

## Services and languages

Python runs the whole live prediction path, not only training: it ingests the feeds, builds the network graph, serves the delay model, runs the simulation, solves the recovery problem and calls the LLM. Java runs the three services that change what people do (rosters, approvals and crew messages) and the API gateway in front of every public call.

| # | Service | Language | What it does | Why this language |
| --- | --- | --- | --- | --- |
| 1 | ingest-service | Python | Replays BTS flights as a live feed, pulls METAR and TAF, publishes Kafka events, writes the Parquet lake | Polars and PyArrow make bulk CSV and Parquet work short and fast |
| 2 | notam-service | Python | Reads NOTAM text with the LLM, validates every field, keeps raw and parsed NOTAMs in MongoDB | Pydantic schemas drive both the LLM’s JSON output and the validation |
| 3 | graph-builder | Python | Every 15 minutes, links flight legs by aircraft and crew into a graph snapshot | NumPy and PyTorch Geometric build the graph the model reads |
| 4 | delay-forecaster | Python | Serves the graph neural network and returns delay ranges per leg | PyTorch inference in the same process as the graph code |
| 5 | risk-engine | Python | Runs 2,000 Monte Carlo paths and scores each crew’s chance of a breach | Vectorised NumPy runs the paths in seconds |
| 6 | recovery-solver | Python | Builds and solves the recovery model with OR-Tools CP-SAT; compiles duty rules into constraints | OR-Tools’ Python API is its most complete one |
| 7 | briefing-service | Python | Writes shift briefings and crew messages with the LLM, checks every number against its source | Same LLM client and validators as the NOTAM service |
| 8 | ml-pipeline | Python | Trains, tunes, backtests and calibrates the models; registers them in MLflow | PyTorch, Ray and MLflow |
| 9 | orchestrator | Python | Airflow DAGs for the nightly retrain with backtest and gate, data quality and the daily NOTAM evaluation | Airflow pipelines are written in Python |
| 10 | crew-ops-api | Java | Console API, scenarios, approvals, separation of duties, audit, live updates | Spring Security, transactions and a typed audit trail |
| 11 | roster-service | Java | The sandbox roster, version checks and the independent legality guard | Strict types and transactions where a mistake changes someone’s working day |
| 12 | notification-service | Java | Crew messages, acknowledgements, retries through an outbox | Reliable delivery with Spring Kafka and the transactional outbox |
| - | ops-console | TypeScript | React and deck.gl map, risk timeline, plan comparison | The browser |
| - | vllm-server | Third party | Serves the LLM on a GPU; a small CPU model stands in locally | The fastest open serving engine |
| 13 | api-gateway | Java | The only public API entry: Keycloak token check, Redis rate limits, a breaker per route, GET retry, correlation ids | Spring Cloud Gateway and Resilience4j are the most complete gateway and breaker pair on Spring Boot 4.2 |

## HLD: architecture, data flow, data and cache

Every 15 minutes the graph-builder turns live flight state into a graph snapshot, the delay model scores it, and the risk engine finds crews in danger. Crews above the risk threshold open a scenario, the solver returns three ranked plans within 60 seconds, and a controller approves one. The roster changes only if the Java legality guard agrees and the roster version has not moved.

Fig. 1 · Architecture

![CrewOps architecture (HLD-1)](diagrams/CrewOps-HLD-1-Architecture.png)

### Data flow and events

Services hand work to each other through Kafka, so any service can restart without losing a cycle. As built, every service consumes its topics: delay-forecaster, risk-engine, recovery-solver, notam-service and briefing-service share their work in a consumer group named after the service (the groups KEDA watches for risk-engine and recovery-solver), commit after handling and send poison messages to `<topic>.dlq`. State that every replica needs (graph-builder’s flight and weather feed, briefing-service’s facts, flight and roster changes in risk-engine and recovery-solver) is read from the start in a group of its own per replica, without commits; what cannot be read there is logged and counted, not sent to `.dlq`, because every start would send it again. A result counts as sent only when the broker has confirmed it; until then the input is not committed. The three Java services consume with Spring Kafka. The HTTP endpoints (POST /forecast, /runs, /solve) remain for tests and manual runs. Every topic has a JSON Schema in `contracts/`, checked in CI from both Java and Python.

| Topic | Key | Producer | Consumers | Holds |
| --- | --- | --- | --- | --- |
| `flight.status.v1` | leg id | ingest-service | graph-builder, risk-engine (actual delays) | Scheduled, estimated and actual times |
| `wx.observation.v1` | ICAO code | ingest-service | graph-builder, briefing-service | Decoded METAR and TAF fields |
| `notam.raw.v1` | station | ingest-service | notam-service | Original NOTAM text |
| `notam.parsed.v1` | NOTAM id | notam-service | briefing-service (graph-builder planned) | Validated restriction |
| `network.snapshot.v1` | run id | graph-builder | delay-forecaster | Lake path of the snapshot (a folder, or `s3://`, `abfs://`, `gs://`) |
| `delay.forecast.v1` | run id | delay-forecaster | risk-engine | p10, p50, p90 per leg and horizon |
| `risk.items.v1` | run id | risk-engine | crew-ops-api, briefing-service, notification-service | Crews above the threshold |
| `recovery.requested.v1` | cluster id | crew-ops-api | recovery-solver | Risk cluster and deadline |
| `recovery.options.v1` | scenario id | recovery-solver | crew-ops-api, briefing-service, notification-service | Ranked plans |
| `roster.changed.v1` | `roster`, one key for all, so changes stay in order | roster-service (outbox) | notification-service, recovery-solver, risk-engine | Committed change and version |
| `rules.changed.v1` | rule set id | crew-ops-api | roster-service | New rule-set version |
| `briefing.ready.v1` | briefing id | briefing-service | crew-ops-api, notification-service | Briefing id and version |

Delivery is at least once, so a repeat must do no harm. recovery-solver stores the event id of each request it answered and skips a redelivery; a new request for the same scenario is always solved. `occurred_at` of `delay.forecast.v1` and `risk.items.v1` is the time the run is for, not the time it was sent; the steps after it take it as “now”. notam-service leaves a NOTAM alone that a person has already decided. delay-forecaster and risk-engine compute again and publish under the same run id; briefing-service writes a new version. Failed messages go to a `.dlq` topic with the error, and a dashboard counts them.

Fig. 2 · One cycle (data flow)

![One cycle, data flow (HLD-2)](diagrams/CrewOps-HLD-2-Data-flow.png)

### Databases

Each store holds one kind of data, and no two services write the same table.

| Store | Holds | Written by | Why this store |
| --- | --- | --- | --- |
| PostgreSQL 17 | Airports, flight legs, flight status (monthly partitions), predictions (daily partitions), crews, pairings, assignments, duty rules, risks, scenarios, options, decisions, audit, outbox | Each table has one owning service | Foreign keys and transactions for rosters; partitions keep the time series fast |
| MongoDB 8 | `notams`, `briefings`, `llm_calls`, `crew_messages` | notam-service, briefing-service, notification-service | Each NOTAM arrives in a different shape; briefings are versioned documents with their sources |
| Redis | Risk board, duty totals, parsed NOTAMs, idempotency keys, solve locks | See the cache strategy | Sub-millisecond reads for data read many times per cycle |
| Kafka | The topics above, kept 7 days; `roster.changed.v1` for good | All services | Replayable hand-offs |
| Object storage | Graph snapshots, MLflow models, backtest reports (raw and curated feed files are planned; nothing writes them yet) | graph-builder, ml-pipeline | Cheap, versioned history for training and replays |

MongoDB is the easiest piece to remove: the four collections become JSONB tables in PostgreSQL, and only the two LLM services and the notification service change.

Fig. 3 · What each store holds

![What each store holds (HLD-3)](diagrams/CrewOps-HLD-3-Databases.png)

### Cache strategy

The cache serves reads that repeat inside one 15-minute cycle. It never holds the only copy of anything, and it never decides whether a roster change is legal.

| Key | Pattern | Writer | Readers | Lifetime and invalidation |
| --- | --- | --- | --- | --- |
| `risk:board:{runId}` and `risk:latest` | Write-through per run, pointer swap | risk-engine | crew-ops-api, console | 2 hours; a new run moves the pointer, so readers never see half a board |
| `crew:duty:{crewId}` | Cache-aside | roster-service | roster-service (`GET /crews/{crewId}/duty`) | 24 hours; rewritten after every committed change; rebuilt from PostgreSQL on a miss |
| `notam:parsed:{hash}` | Read-through on text + prompt version + model version | notam-service | notam-service | 7 days; a new prompt or model version changes the hash |
| `idem:{key}` | SET NX | crew-ops-api | crew-ops-api | 24 hours; the unique constraint in PostgreSQL is the final guard |
| `idem:recovery-solver:{eventId}` | Set after the answer is on Kafka | recovery-solver | recovery-solver | 24 hours; a redelivered request is not solved twice |
| `lock:solve:{clusterId}` | Lock with a token | recovery-solver | recovery-solver | 90 seconds; the scenario version in PostgreSQL fences a late writer |
| Compiled duty rules | In-process | roster-service (Caffeine), risk-engine and recovery-solver | The same services | roster-service reads the active version for every check; the Python services keep `rules/part117.json` until a restart |
| Gateway rate-limit buckets | Token bucket per user and route | api-gateway | api-gateway | Refilled all the time; if Redis is down, requests pass and a metric counts them |

Stampedes are avoided with one rebuild per key behind a short lock, and the TTLs of the risk board, the stored forecast and the duty totals get up to 10% random jitter. If Redis is down, the console shows an empty risk board marked stale until Redis is back, and the gateway stops limiting callers; CircuitBreakerOpen, RiskBoardStale and RateLimitFailOpen report it. New plans also wait for Redis, because the solver reads the forecast from there: without it the solver answers “no plan” with the reason `NO_FORECAST`, never a plan for another day.

Fig. 4 · Cache strategy

![Cache strategy (HLD-4)](diagrams/CrewOps-HLD-4-Cache-strategy.png)

## AI and ML

Five parts learn or generate; the solver is optimisation, not ML, because legality must be exact. Each learned part has a simpler baseline it must beat, and a test that can fail.

| Part | Method | Inputs | Output | How it is evaluated | Pass mark |
| --- | --- | --- | --- | --- | --- |
| Delay forecast | Heterogeneous graph neural network: GATv2 layers over legs, airports and aircraft, a GRU memory per airport, quantile heads | Schedule, inbound delay, turn slack, weather by airport-hour, NOTAM flags, hour and weekday | p10, p50, p90 departure delay per leg at 2, 4 and 6 hours | Pinball loss and p50 error on later months the model never saw | Beats both baselines on every horizon |
| Baseline 1 | Propagation: inbound delay minus turn slack, pushed along each aircraft’s rotation | Same snapshot | One number per leg | Same backtest | Reference |
| Baseline 2 | Quantile gradient boosting (scikit-learn HistGradientBoostingRegressor) on tabular features | Same features, no graph | p10, p50, p90 | Same backtest | Reference |
| Calibration | Split conformal adjustment per horizon | Calibration month | Wider or narrower p10 to p90 | Share of actual delays inside p10 to p90 | 75 to 85% |
| Breach risk | Monte Carlo: 2,000 delay paths with a shared shock per airport and hour, pushed through rotations and crew connections | Calibrated quantiles, pairings, duty totals | Chance of a duty breach and of a missed connection per crew | Brier score and a reliability curve on replayed days | Better Brier score than the propagation baseline |
| NOTAM reading | LLM with JSON-schema structured output, then code checks | NOTAM text | Airport, runway, time window, capacity effect, confidence | Field-level F1 and exact time windows on 300 synthetic NOTAMs with known readings (so far measured only with the rule-based stand-in) | F1 0.90 or better; anything unsure goes to a person |
| Briefings | LLM writes from a fixed fact sheet | Risks, plans, NOTAMs, weather | Shift briefing and crew messages | Grounding check: every number and flight must appear in the facts | 100% grounded, or the text is regenerated or replaced by a template |

**Models used.** The GNN is ours. The LLM is an open model with an Apache 2.0 licence: Qwen2.5-7B-Instruct on vLLM when a GPU is switched on, and Qwen2.5-0.5B-Instruct on CPU through Hugging Face transformers for local runs and CI. Both sit behind the same OpenAI-compatible client, so switching is configuration. Neither has run on the build machine: local runs and tests use a rule-based stand-in, and the 0.5B model runs only in a weekly CI job.

### MLOps

- **Training:** a Ray job trains the GNN and both baselines on the same months, and Ray Tune searches layer sizes, learning rate and dropout on validation pinball loss.
- **Tracking:** every run logs its data window, code version, metrics and a backtest report to MLflow.
- **Promotion:** a model that passes the gate gets the `candidate` alias, and moves to `champion` only after the ML owner approves, with a call to crew-ops-api (the console has no page for it; see the runbook). The approval is audited. The forecaster looks at the alias every 5 minutes (`MODEL_CHECK_S`) and loads a new version by itself. Shadow scoring is only for a comparison by hand: with `SHADOW_MODEL_URI` set, `POST /forecast` answers with both models. Snapshots on Kafka are scored by the champion alone, and no shadow result is stored.
- **Monitoring:** forecasts per outcome (model or baseline) and latency. Live coverage of p10 to p90, live p50 error and feature drift are not built: nothing compares forecasts with actual times after the backtest, so a model that gets worse shows only in the next backtest.
- **Reproducibility:** fixed seeds for Monte Carlo and training, locked dependencies with uv, and snapshot paths stored with every prediction run.

Fig. 5 · ML pipeline and promotion gate

![ML pipeline and promotion gate (HLD-7)](diagrams/CrewOps-HLD-7-ML-pipeline.png)

Fig. 6 · Sequence: model promotion

![Model promotion sequence (LLD-7)](diagrams/CrewOps-LLD-7-Model-promotion-flow.png)

## Datasets and licences

Only public or synthetic data is used, and no real crew or airline data. Raw downloads stay in object storage; the repository holds loaders, small samples and derived features.

| Data | Source | What it gives | Licence or terms | Use |
| --- | --- | --- | --- | --- |
| Flights | [BTS Reporting Carrier On-Time Performance](https://www.transtats.bts.gov/DatabaseInfo.asp?QO_VQ=EFD), 1987 to now | Scheduled and actual times per flight; carriers must report the [aircraft tail number](https://www.law.cornell.edu/cfr/text/14/234.4) | Public US government data | Rotations, the replay feed, training and backtests |
| Historic weather | [Iowa Environmental Mesonet ASOS archive](https://mesonet.agron.iastate.edu/request/download.phtml) | Hourly METAR observations by airport, many years back | Free download; the page states no licence, so we keep only derived features and credit the source | Weather features for training |
| Live weather | [Aviation Weather Center Data API](https://aviationweather.gov/data/api/) | Current METAR and TAF; last 30 days only | US government service; 100 requests a minute | Live features in the demo |
| Airports | [OurAirports](https://ourairports.com/data/) | ICAO and IATA codes, coordinates, runways | Public domain | Airport nodes, runway checks for NOTAMs |
| Duty rules | [14 CFR Part 117](https://law.cornell.edu/cfr/text/14/part-117) | Flight duty, flight time and rest limits | Public US regulation | First rule set, simplified and marked as such |
| Crews and pairings | Our generator, built from BTS schedules | Crews, bases, qualifications, pairings | Ours | Everything crew-related |
| NOTAMs | Our generator, using the ICAO NOTAM format, plus 300 generated examples with known readings | Text with a known correct reading | Ours | LLM tests and evaluation |
| LLM | [Qwen2.5-7B-Instruct and Qwen2.5-0.5B-Instruct](https://qwenlm.github.io/blog/qwen2.5-llm) | NOTAM reading and briefings | Apache 2.0 | GPU and CPU paths |
| Flights for the model (as built) | nycflights13: the BTS records of every 2013 departure from EWR, JFK and LGA, with hourly weather | 320,859 legs with tail numbers after cleaning | CC0 | Training and the Nov–Dec 2013 backtest |
| Airports (as built) | airportsdata package | Codes, time zones, coordinates | MIT | Airport nodes and the simulated airline |

A DGCA rule set can be added later as a second JSON file; the rule compiler and the Java guard read any rule set that passes the schema.

## Cloud deployment

AWS is the recommended cloud, and the same Helm chart also runs on Azure and Google Cloud; only the managed services and identity wiring change. Terraform for each cloud lives in `deploy/terraform/{aws,azure,gcp}` and is checked in CI with `terraform fmt` and `terraform validate` only, never applied.

**Why AWS first:** the flight and weather data are US public data, Amazon MSK and EKS GPU node groups cover the Kafka and LLM needs without extra products, and MongoDB Atlas runs on AWS with a private link to the VPC. Corridor Router’s three-cloud setup is reused, so all your projects deploy the same way.

| Need | AWS | Azure | Google Cloud |
| --- | --- | --- | --- |
| Kubernetes | Amazon EKS, 3 zones | AKS | GKE Standard, Dataplane V2 |
| GPU for vLLM, starts at 0 nodes | g6.xlarge node group (NVIDIA L4) | Standard\_NC4as\_T4\_v3 pool (NVIDIA T4) | g2-standard-8 pool (NVIDIA L4) |
| PostgreSQL 17 | Amazon RDS for PostgreSQL, Multi-AZ in prod | Azure Database for PostgreSQL Flexible Server | Cloud SQL for PostgreSQL |
| MongoDB 8 | MongoDB Atlas on AWS | MongoDB Atlas on Azure | MongoDB Atlas on Google Cloud |
| Redis | Amazon ElastiCache (Valkey or Redis OSS) | Azure Managed Redis | Memorystore for Redis |
| Kafka | Amazon MSK with IAM auth | Azure Event Hubs Premium (Kafka endpoint) | Managed Service for Apache Kafka |
| Object storage | Amazon S3 | Azure Blob Storage | Cloud Storage |
| Images | Amazon ECR, scan on push | Azure Container Registry | Artifact Registry |
| Secrets | Secrets Manager with External Secrets Operator | Key Vault with the Secrets Store CSI driver | Secret Manager with External Secrets Operator |
| Pod identity | EKS Pod Identity | Microsoft Entra Workload ID | GKE Workload Identity |
| Airflow | Amazon MWAA, or Airflow on EKS | Airflow on AKS with the official Helm chart | Cloud Composer, or Airflow on GKE |
| Way in (Gateway API) and TLS | Gateway API through the AWS Load Balancer Controller (an ALB), ACM, AWS WAF | Application Gateway for Containers | GKE Gateway, Google-managed certificates, Cloud Armor |
| Console files | S3 and CloudFront | Blob Storage static website with Front Door | Cloud Storage with Cloud CDN |
| Monitoring | Managed Prometheus, Managed Grafana, X-Ray | Azure Monitor managed Prometheus, Managed Grafana, Application Insights | Managed Service for Prometheus, Cloud Trace, Grafana |
| Sign-in | Keycloak on EKS, or Amazon Cognito | Keycloak on AKS, or Microsoft Entra ID | Keycloak on GKE, or Identity Platform |

**Why MongoDB Atlas rather than each cloud’s own MongoDB-compatible service:** Amazon DocumentDB, Azure Cosmos DB for MongoDB and Firestore’s MongoDB compatibility each implement part of the MongoDB API, so tests that pass on MongoDB 8 locally could fail in the cloud. Atlas runs the same MongoDB on all three clouds.

**Environments:** `dev` uses one zone, no high availability and zero GPU nodes; `prod` uses three zones, Multi-AZ PostgreSQL, a three-node Atlas cluster and one GPU node. [AWS](../cloud-aws.md), [Azure](../cloud-azure.md) and [Google Cloud](../cloud-gcp.md) each have a step-by-step guide with the main cost drivers.

Fig. 7 · CrewOps on AWS

![CrewOps on AWS (HLD-6)](diagrams/CrewOps-HLD-6-AWS-deployment.png)

## Docker and Kubernetes

Every service ships as one small, non-root image, and one Helm chart deploys them all; Docker Compose runs the same images on a laptop.

### Images

| Image | Base and build | Notes |
| --- | --- | --- |
| Java services (4) | Multi-stage: Maven 3.9 on Eclipse Temurin 25 JDK, then Temurin 25 JRE | Spring Boot layered jar; runs as user 10001; optional AOT cache for faster start, kept only if a test shows it helps |
| Python services (7 long-running) | Multi-stage: `python:3.13-slim`; one image for every Python service, versions pinned in `pyproject.toml`, installed with pip | CPU PyTorch wheel for forecaster and graph-builder; runs as user 10001; read-only root file system |
| ml-pipeline | The Python services' image | A Compose job and a Kubernetes CronJob; Ray Tune runs inside it. Dockerfile.gpu has the CUDA build of PyTorch, but no code uses a GPU yet |
| vllm-server | The official `vllm/vllm-openai` image, version pinned | Only on the GPU pool |
| ops-console | Node 22 build, then an unprivileged nginx image serving static files | Config injected at start |

All images get an SBOM from Syft and a Grype scan in CI, and the build fails on a high or critical finding with a fix available. Images are built and scanned in CI, never pushed.

### Docker Compose (local)

`docker compose up` starts PostgreSQL 17, MongoDB 8, Redis, Redpanda (Kafka API), MinIO (S3 API), Keycloak, MLflow, the OpenTelemetry Collector, Jaeger, Prometheus, Grafana, Loki, Alertmanager, Mailpit, all 13 services and the console, every port bound to 127.0.0.1. A `replay` profile plays one recorded disruption day at 10 times speed; a `gpu` profile adds vLLM. The airflow profile adds the orchestrator, and the chaos profile puts Toxiproxy between the services and their stores.

### Kubernetes

| Concern | Design |
| --- | --- |
| Packaging | One Helm chart with a block per service in values.yaml; `values-aws.yaml`, `values-azure.yaml`, `values-gcp.yaml`, `values-kind.yaml` |
| Namespaces | `crewops-app` (Java, console), `crewops-ml` (Python services, Ray, Airflow), `crewops-llm` (vLLM) |
| Node pools | Java pool, Python pool, batch pool with spot nodes, GPU pool tainted `nvidia.com/gpu` and starting at 0 nodes |
| Scaling | HPA on CPU for crew-ops-api; KEDA on Kafka consumer lag for risk-engine and recovery-solver (off by default); solver pods take one solve each |
| Availability | 2 or more replicas for every live service, PodDisruptionBudgets, topology spread across zones |
| Probes | Spring Boot liveness and readiness groups; FastAPI `/health/live` and `/health/ready`, ready only once models and rules are loaded |
| Security | Pod Security Standard `restricted`, default-deny NetworkPolicies with only the listed flows allowed, no service-account token unless needed |
| Secrets | External Secrets Operator or the Key Vault CSI driver; nothing secret in values files. CI compares the names with Terraform’s |
| First install | A setup Job after install and upgrade makes the network tables and, on MSK, the Kafka topics; the roster is loaded by hand (`crewops roster seed`) |
| Batch | Airflow with the KubernetesExecutor; nightly training as a CronJob, with Ray Tune inside the job |
| Releases | Rolling updates with `maxUnavailable: 0`; model changes go through MLflow aliases, not image tags |
| Local check | CI installs the chart in kind with `values-kind.yaml` and replays a short disruption through it |
| Way in | Gateway API 1.5+ Gateway and HTTPRoutes (Envoy Gateway, or the cloud’s controller): API paths to api-gateway, the rest to the console; Ingress is a fallback, off by default |
| Optional switches | Istio ambient mutual TLS, Chaos Mesh experiments, InferencePool for two or more vLLM replicas, and an in-release OpenTelemetry Collector, Loki and Alertmanager; all off by default |

Fig. 8 · Kubernetes layout

![Kubernetes layout (HLD-5)](diagrams/CrewOps-HLD-5-Kubernetes.png)

## LLD: every service

Each service below lists what someone needs to start coding it. Shared rules: every event and API body has a schema in `contracts/`; every service exports OpenTelemetry traces and Prometheus metrics; every Python service is FastAPI with Pydantic models and every Java service is Spring Boot 4.2 on virtual threads; configuration comes from environment variables with safe defaults for Compose.

Fig. 9 · Java services, classes

![Java services classes (LLD-1)](diagrams/CrewOps-LLD-1-Java-services.png)

Fig. 10 · Python prediction and solving, modules

![Python prediction and solving modules (LLD-2)](diagrams/CrewOps-LLD-2-Python-prediction-and-solver.png)

Fig. 11 · LLM services, modules

![LLM services modules (LLD-3)](diagrams/CrewOps-LLD-3-LLM-services.png)

Fig. 12 · PostgreSQL data model

![PostgreSQL tables (LLD-4)](diagrams/CrewOps-LLD-4-PostgreSQL-tables.png)

Fig. 13 · Sequence: disruption recovery

![Crew recovery sequence (LLD-5)](diagrams/CrewOps-LLD-5-Crew-recovery-flow.png)

Fig. 14 · Sequence: NOTAM to checked restriction

![NOTAM to checked restriction sequence (LLD-6)](diagrams/CrewOps-LLD-6-Pilot-notice-flow.png)

### Folder layout

```
aviation/crewops/
├── README.md
├── contracts/                 # event schemas, tables, Redis keys, roster API, live feed
├── rules/                     # part117.json and 15 shared fixtures
├── services/
│   ├── java/                  # Maven multi-module, Java 25, Spring Boot 4.2
│   │   ├── crewops-common/    # rule set, LegalityGuard, events, audit chain
│   │   ├── api-gateway/
│   │   ├── crew-ops-api/
│   │   ├── roster-service/
│   │   └── notification-service/
│   └── python/                # one package, Python 3.13
│       └── src/crewops/       # common, data, ingest, graph, forecaster, risk,
│                              # solver, notam, briefing, ml
├── ml/                        # model card, results, local MLflow runs
├── orchestration/dags/        # Airflow DAGs
├── frontend/                  # React 19 + deck.gl console
├── deploy/
│   ├── compose/               # docker-compose.yml, profiles, Loki, Alertmanager, Toxiproxy
│   ├── helm/crewops/          # chart and values per cloud and kind
│   ├── terraform/{aws,azure,gcp}/
│   └── security/              # gitleaks rules, scan exceptions
├── docs/                      # design, runbook, cloud guides, diagrams
└── tests/                     # e2e (replay_day), load (k6), chaos (Toxiproxy)
```

### 1. ingest-service (Python)

- **Does:** replays BTS months as a live feed at a chosen speed, polls METAR and TAF, splits NOTAM text, and lands every raw file in the lake.
- **API:** `POST /replay {seed, day, speed, start, storm_hub}`, `GET /replay/status`, `POST /replay/stop`.
- **Events out:** `flight.status.v1`, `wx.observation.v1`, `notam.raw.v1`.
- **Data:** none of its own as built: it writes to Kafka only. `flight_leg` is filled by `crewops roster seed`; the tables `flight_status` (partitioned by month) and the `raw/` and `curated/` Parquet files are designed, and nothing writes them yet.
- **Modules:** `bts_loader` (Polars, column types fixed), `metar_decoder`, `replay_clock`, `producer` (confluent-kafka, idempotent producer).
- **Failures:** a bad row goes to a quarantine file with the reason; the weather API’s 429 triggers back-off within its 100 requests a minute; replay resumes from its last offset after a restart.
- **Config:** `KAFKA_BOOTSTRAP`, `METAR_URL`, `NOTAM_URL`, `AIRPORTS`, `POLL_EVERY_S`; the speed of a replay is in its request.
- **Scaling:** one replica; there is no leader election, and a second one could run a replay of its own.
- **Tests:** loader on a 1,000-row sample with known answers; replay ordering; contract tests on every event.
- **As built:** METAR and NOTAM sources sit behind a rate limiter (100 calls a minute), retry with full jitter, a breaker and a bulkhead of 4; POST /replay plays a simulated day (port 8090). A leg is announced six hours before departure, the longest forecast horizon. An event the broker does not confirm is sent again before the next one.

### 2. notam-service (Python)

- **Does:** turns NOTAM text into a validated restriction, or sends it to a person.
- **API:** `GET /notams?icao=&status=`, `POST /notams/review/confirm` and `POST /notams/review/correct` with `notam_id` in the body (`POST /notams/{id}/confirm` and `/correct` stay for calls that do not pass the gateway, which refuses the id’s slash).
- **Events:** in `notam.raw.v1`; out `notam.parsed.v1`.
- **Data:** MongoDB `notams` (indexes: unique `notam_id`; `(icao, valid_from)`; `status`) and `llm_calls` (TTL index, 30 days); Redis `notam:parsed:{hash}`.
- **Modules:** `NotamSchema` (Pydantic), `LlmClient` (OpenAI-compatible, vLLM or CPU model), `NotamValidator` (ICAO code exists, runway belongs to the airport and is the closed one, window equals items B and C, type and EST flag match the text, capacity effect matches the planning table, no daily hours in item D), `ReviewQueue`.
- **Flow:** cache lookup, LLM with the JSON schema, validation, save, publish or queue for review.
- **Failures:** LLM timeout after 20 seconds and up to six calls in all (two rounds, because an answer that is not JSON is asked for once more, each with two retries), then the NOTAM is queued for review; it is never dropped. The same text again never undoes a person’s confirm or correct.
- **Config:** `LLM_BASE_URL`, `LLM_MODEL`, `PROMPT_VERSION`, `CONFIDENCE_MIN=0.8`.
- **Scaling:** stateless; batches of 16 NOTAMs per LLM call.
- **Tests:** the 300 labelled NOTAMs with a rule-based stand-in in unit tests; the real CPU model in CI; F1 gate 0.90.
- **As built:** consumes notam.raw.v1 (group `notam-service`; while MongoDB is away the message is read again after a pause); POST /notams/parse and GET /notams/review on port 8094. The LLM client has retry with full jitter, a breaker (5 failures, 30 s open), a bulkhead of 16 and a 20 s timeout; MongoDB stores sit behind one breaker. Quality so far measured only with the rule-based stand-in.

### 3. graph-builder (Python)

- **Does:** keeps live state for every leg and, every 15 minutes, writes a graph snapshot.
- **Events:** in `flight.status.v1`, `wx.observation.v1`; out `network.snapshot.v1`.
- **Data:** in-memory leg state of the last two days, rebuilt from the retained Kafka events on start; snapshots as Parquet plus a PyTorch Geometric `HeteroData` file in the lake.
- **Modules:** `LegState`, `SnapshotBuilder` (node types: leg, airport, aircraft; edge types: rotation, crew connection, departs, arrives), `FeatureEncoder` (shared with training, so features match exactly).
- **Failures:** a snapshot is published only after it is fully written; a missed cycle is logged and the next one carries on.
- **Config:** `SNAPSHOT_EVERY=15m`, `HORIZON_HOURS=6`.
- **Scaling:** one replica; there is no leader election, and a second one would publish snapshots of its own; the target is under 30 seconds per snapshot for a full US day, measured in the load test.
- **Tests:** rotation and crew edges on a hand-built day; the same encoder output in training and serving.
- **As built:** a FastAPI service on port 8096 (GET /state, POST /snapshots) with a Kafka consumer for flight.status.v1 and wx.observation.v1; seeded from the simulated airline for local runs.

### 4. delay-forecaster (Python)

- **Does:** loads the champion model and returns calibrated delay ranges for every leg in a snapshot.
- **API:** `POST /forecast {legs}`, `GET /model` (version and alias).
- **Events:** in `network.snapshot.v1`; out `delay.forecast.v1`.
- **Data:** none of its own as built: forecasts go to Kafka, and risk-engine keeps the one it scored in Redis for 2 hours. The tables `delay_prediction` and `model_run` are designed, and nothing writes them yet, so a decision cannot be traced back to its model run.
- **Modules:** `ModelLoader` (MLflow `models:/delay-gnn@champion`), `DelayGNN`, `ConformalAdjuster`, `ShadowScorer` (runs the candidate beside the champion, on POST /forecast only).
- **Failures:** if the model cannot load, the service stays not-ready and the propagation baseline answers instead, marked as such.
- **Config:** `MODEL_URI`, `SHADOW_MODEL_URI`, `MODEL_CHECK_S`.
- **Scaling:** CPU only; nothing moves the model to a GPU.
- **Tests:** a fixed snapshot gives fixed outputs (seeded); quantiles never cross after adjustment.
- **As built:** consumes network.snapshot.v1 (group `delay-forecaster`), scores the snapshot's feature rows from the lake (graph.pt with the graph model) and publishes delay.forecast.v1 under the snapshot's run id; POST /forecast takes legs with whatever actual times are known for manual runs. Without a configured model it is ready and the baseline answers; a configured model that fails to load makes it not ready. The event’s `occurred_at` is the time the forecast is made for (the snapshot’s time), which risk-engine and recovery-solver use as “now”. The target is departure delay in minutes. Model loading has a timeout, a retry and a registry breaker; while the model is missing, the propagation baseline answers, marked as such.

### 5. risk-engine (Python)

- **Does:** turns delay ranges into each crew’s chance of a duty breach or a missed connection.
- **Events:** in `delay.forecast.v1`; out `risk.items.v1`.
- **Data:** the table `risk_item` is designed, and nothing writes it yet; Redis `risk:board:{runId}` and `risk:latest`.
- **Modules:** `PathSampler` (2,000 paths, shared airport-hour shocks, seeded by run id), `Propagator` (minimum turn time per airport), `BreachScorer` (rules from the compiled rule set), `RiskPublisher` (threshold 0.3; groups crews that share legs into clusters).
- **Failures:** a run that misses its 3-minute budget publishes nothing and the previous board stays, flagged as stale.
- **Config:** `PATHS=2000`, `RISK_THRESHOLD=0.3`.
- **Scaling:** KEDA on consumer lag; work split by airport cluster.
- **Tests:** property tests that probabilities lie in 0 to 1 and grow with delay; reliability on replayed days.
- **As built:** runs on the simulated airline (the roster `crewops roster seed` gives roster-service). Consumes delay.forecast.v1 (group `risk-engine`), debounced so a burst of forecasts makes one run for the forecast’s own day and time, with departed legs pinned to their actual delays from flight.status.v1 and the crew world kept in step through roster.changed.v1 (both read in a group of its own per replica); stores the scored forecast as `risk:forecast:{runId}` for the solver. POST /runs scores a forecast run on request. Redis sits behind a breaker (the last board stays, marked stale). Load shedding keeps at most 32 requests in flight and sheds reads first.

### 6. recovery-solver (Python)

- **Does:** compiles duty rules into CP-SAT constraints and returns up to three distinct legal plans within the deadline.
- **Events:** in `recovery.requested.v1`, `roster.changed.v1`; out `recovery.options.v1`.
- **Data:** the crew world in memory (the simulated airline plus `roster.changed.v1`), rules from the rule-set file, the forecast from Redis.
- **Modules:** `RuleCompiler` (JSON rule set to constraints, schema-checked), `RecoveryModel` (moves: swap, reserve call-out, deadhead, cancel), `PlanRanker` (cost, robustness from Monte Carlo samples, number of crews changed), `SolveWorker` (Redis lock per cluster, deadline 60 seconds).
- **Failures:** no feasible plan returns an explicit “no legal plan” with the binding rules; a timeout returns the best plans found so far, marked as not proven optimal.
- **Config:** `MAX_PLANS=3`, `WORKERS=8`; the deadline of a solve is in its request.
- **Scaling:** one solve per pod; KEDA adds pods as requests queue.
- **Tests:** Hypothesis-generated rosters where every returned plan must pass the Java guard’s rule fixtures; solve time on replayed days.
- **As built:** consumes recovery.requested.v1 (group `recovery-solver`; a locked cluster is read again after a pause, a redelivery of the same request is skipped) and plans against the forecast the risk run scored (`risk:forecast:{runId}`), with that forecast’s time as “now”: a duty that has begun is not handed to another crew, and a flight that has left is not cancelled. Without a stored forecast it answers TIMEOUT_NO_PLAN with the reason `NO_FORECAST`. It works on the simulated airline, kept in step through roster.changed.v1. Each answer names the roster version of its request, and is planned on that version or a newer one: a copy that is behind is waited for up to 20 s, then the answer is TIMEOUT_NO_PLAN with the reason `ROSTER_BEHIND`. crew-ops-api shows a TIMEOUT_NO_PLAN as “No answer”, not as “No legal plan”. POST /solve (optional Idempotency-Key) does the same on request. A solve is never shed; reads are shed above 16 in flight.

### 7. briefing-service (Python)

- **Does:** writes the shift briefing and crew message text from a fixed fact sheet.
- **API:** `POST /briefings {shift_id}`, `GET /briefings/{id}?version=`.
- **Events:** out `briefing.ready.v1`.
- **Data:** MongoDB `briefings` (unique `(shift_id, version)`) and `crew_messages`.
- **Modules:** `FactSheet`, `BriefingWriter`, `GroundingCheck`, `BriefingStore`.
- **Failures:** a draft that fails the grounding check is regenerated once, then replaced by a plain template filled from the facts.
- **Tests:** a briefing that invents a number must fail; template fallback path.
- **As built:** every replica reads risk.items.v1, recovery.options.v1, notam.parsed.v1 and wx.observation.v1 from the start into its fact sheet; the shared group `briefing-service` gives each new risk run, plan or NOTAM to one replica, which writes one briefing per shift after a burst (debounced). The shift follows the time of the data, a NOTAM that has ended is left out, each scenario keeps its newest plan for one shift, and before the first risk run the text says so instead of “no crew at risk”; POST /briefings and GET /briefings?shift\_id= on port 8095; same LLM client and guards as the NOTAM service; one regeneration, then the template.

### 8. ml-pipeline (Python)

- **Does:** builds datasets, trains and tunes models, calibrates, backtests and registers them.
- **Entry points:** `crewops-ml train` (builds the dataset; `--tune` searches first), `backtest`, `gate`, `register` (Typer CLI, run by Airflow or by hand).
- **Data:** reads the 2013 New York set that ships as a package, or synthetic data; writes MLflow runs, models and reports.
- **Tests:** a tiny dataset trains in under a minute on CPU in CI; the gate rejects a model that is worse than a baseline.
- **As built:** crewops ml train trained the three models on nycflights13 on CPU in 363 s and the gate passed; runs go to the MLflow server when `MLFLOW_TRACKING_URI` is set, else to a local file store. The Kubernetes CronJob and the Compose job only train on synthetic data and log it.

### 9. orchestrator (Python)

- **DAGs:** as built below. `ingest_month`, `build_features`, `drift_check` and `replay_day` are planned.
- **Rules:** every task is idempotent by run date; retries 3 times, except the two gates, whose verdict stays the same; failures alert.
- **Tests:** import tests, and in CI the real Airflow finds all three DAGs and runs data\_quality and notam\_eval\_daily.
- **As built:** DAGs nightly\_retrain, data\_quality and notam\_eval\_daily, run by Airflow 3 in the airflow Compose profile. Airflow and crewops need different versions of the same libraries, so one image holds a virtual environment for each. nightly\_retrain trains on the same 2013 data every night.

### 10. crew-ops-api (Java 25, Spring Boot 4.2)

- **Does:** the console’s API: risks, scenarios, approvals with four-eyes rules, rule-set approvals, model promotions, audit.
- **API:** `GET /api/v1/risks`, `GET /api/v1/scenarios/{id}`, `POST /api/v1/scenarios/{id}/approve` (header `Idempotency-Key`), `POST /api/v1/rule-sets/{id}/approve`, `POST /api/v1/models/{name}/promote`, `GET /api/v1/stream` (server-sent events).
- **Security:** Keycloak OAuth2 resource server; roles controller, scheduler, viewer, rules-owner, ml-owner; the person who requests a change cannot approve it.
- **Data:** owns `scenario`, `decision` (unique `idempotency_key`) and `audit_event` (append-only, each row hashes the previous one).
- **Classes:** `ScenarioController`, `ScenarioService`, `RiskBoardReader`, `AuditLog`, `RecoveryRequestPublisher`.
- **Failures:** a repeated approval returns the first result; if roster-service answers 409, the scenario stays open and the console offers a re-solve.
- **Tests:** MockMvc with Spring Security tests, Testcontainers for PostgreSQL, Redis and Kafka, ArchUnit layer rules.
- **As built:** also POST /api/v1/scenarios/{id}/reject (with a reason) and /resolve, and change requests for rule sets and model promotions that a second person approves. recovery.requested.v1 and rules.changed.v1 leave through ops.outbox\_event. roster-service is called with a Keycloak client-credentials token through retry, breaker, time limit and bulkhead. Prioritised load shedding never sheds approvals.

### 11. roster-service (Java 25, Spring Boot 4.2)

- **Does:** owns the sandbox roster and its version, and applies a change only after the legality guard passes.
- **API:** `POST /rosters/apply {option_id, expected_version}`, `GET /crews/{id}/duty`, `GET /rosters/version` (ETag).
- **Data:** owns `crew_member`, `pairing`, `assignment` (unique `(crew_id, valid_from)`; index on `(pairing_id)`), `duty_rule`, `outbox_event`; Redis `crew:duty:{crewId}`.
- **Classes:** `RosterChange` (sealed: `Swap`, `Reserve`, `Deadhead`, `Cancel`, all records), `LegalityGuard`, `DutyTotals`, `RosterRepository`.
- **Flow:** one transaction: check version, run the guard, write assignments, bump the version, write the outbox row.
- **Failures:** version moved returns 409 with the new version; any guard violation returns 422 with the rule codes.
- **Tests:** the shared rule fixtures that the Python compiler also runs (same inputs, same verdicts); jqwik property tests; Testcontainers.
- **As built:** internal only, with no gateway route; takes the option id as Idempotency-Key and returns the first result for a repeat; answers 503 fast when PostgreSQL is away.

### 12. notification-service (Java 25, Spring Boot 4.2)

- **Does:** sends each affected crew a message and tracks acknowledgements.
- **API:** `POST /acks/{messageId}`, `GET /messages?crewId=`. A crew token reads and acknowledges only the messages of its own `crew_id` claim; ops roles see every crew’s.
- **Events:** in `roster.changed.v1`, `briefing.ready.v1`.
- **Classes:** `ChangeListener`, `MessageComposer`, `OutboxRelay`, `AckTracker`.
- **Failures:** exponential back-off for 6 tries, then the duty officer sees the message as undelivered; no acknowledgement after 30 minutes escalates.
- **Tests:** outbox relay at-least-once with duplicate suppression; escalation timer.
- **As built:** the crew channel sits behind a breaker and a bulkhead of 10 (open: the message stays PENDING); the live WebSocket feed at /ws/notifications sends every event from every replica.

### ops-console (TypeScript)

React with deck.gl: a network map coloured by risk, a timeline of risks for the next 6 hours, side-by-side plan comparison, NOTAM review and briefings. Rule-set and model approvals have no page; they are calls to crew-ops-api. Built with React 19 and deck.gl 9.4, Keycloak sign-in with PKCE, a WebSocket live feed with server-sent events as the fallback, and a demo mode on made-up data. 62 Vitest tests, 99.8% line coverage.

## API gateway

Every public API call enters through `api-gateway` (Spring Cloud Gateway 5.1.1 on WebFlux, Spring Cloud 2026.0.1, port 8080). In Kubernetes a Gateway API Gateway and its HTTPRoutes send API paths to it and everything else to the console; Ingress is only a fallback and is off. roster-service has no route: only crew-ops-api calls it.

| Path | Goes to | Breaker and retry | Rate limit per user (per second, burst) |
| --- | --- | --- | --- |
| `/api/v1/stream` (SSE) | crew-ops-api | none; no response timeout | 1, 5 |
| POST approve, reject and resolve of a scenario, approve of a change request | crew-ops-api | a breaker of their own; never retried; up to 15 s | 20, 40 |
| `/api/v1/**`, everything else | crew-ops-api | breaker; GET retried | 20, 40 |
| `/forecast/**` | delay-forecaster | breaker; GET retried | 10, 20 |
| `/risk/board/latest`, `/risk/runs/**` | risk-engine | breaker; GET retried | 10, 20 |
| `POST /notams/parse` | notam-service | a breaker of its own; never retried; up to 55 s | 10, 20 |
| `/notams/**`, everything else | notam-service | breaker; GET retried | 10, 20 |
| `/briefings/**` | briefing-service | breaker; GET retried; up to 55 s | 5, 10 |
| `/messages`, `/acks/**` | notification-service | breaker; GET retried | 5, 10 |
| `/ws/**` (WebSocket) | notification-service | none (long-lived) | 1, 5 |

- **Token check at the edge.** A Keycloak JWT with a valid signature, expiry and issuer, or 401 before any service. Each service checks the token and its roles again, the Python services too: ops roles read, and controller, scheduler or dispatcher act. Health and metrics stay open. On `/ws/**` the token may come in the query, because browsers cannot set headers on a WebSocket.
- **Rate limits.** A Redis token bucket per user; a request without a valid token is a 401 first and is not limited. 429 with `Retry-After` and the IETF RateLimit headers (draft 12). If Redis fails the gateway lets requests through and counts them in `crewops_gateway_ratelimit_failopen_total`, because failing closed would turn a cache outage into a console outage.
- **Breakers, retries, timeouts.** One Resilience4j breaker per service, and one more each for decisions and for reading a NOTAM (window 20 calls, opens at 50% failures, 10 s open). A failure answers `503 {"status":"DEGRADED"}` with `Retry-After: 10`. Only GET is retried (2 tries); 2 s to connect, 5 s per try, 8 s in all. Three routes may take longer, because their services do: decisions (15 s per try, 16 s in all), briefings and `POST /notams/parse` (55 s and 56 s).
- **Correlation ids.** `X-Correlation-Id` is kept or created, passed on, returned on every answer and written on every log line. `Idempotency-Key` passes through unchanged, and a POST is sent once.

Why a gateway: one checked door means one place for limits and breakers, and services never see a call without a valid token. Why Spring Cloud Gateway: it runs on the same Spring Boot 4.2 line, has a Redis rate limiter built in, and pairs with Resilience4j.

## Resilience patterns

Every call that leaves a service has a guard and a planned fallback, so one slow or dead dependency degrades one feature instead of the console. Around a call the order is retry, breaker, time limit, bulkhead, then the call, so a retry stops as soon as the breaker opens.

| Where | Pattern | Falls back to | Why |
| --- | --- | --- | --- |
| api-gateway, every route | Breakers, GET retry, timeouts, Redis rate limit | 503 DEGRADED with Retry-After; limits fail open | One service failing must not hold the console’s threads |
| crew-ops-api, incoming | Prioritised load shedding: reads over 48 running, other writes over 96, approvals never | 429 with Retry-After for the shed request | Under overload a read can wait; an approval must not |
| crew-ops-api → roster-service | Retry (3, only with the option id as key), breaker, 4 s time limit, bulkhead of 20 | 503 at once while open | A repeat cannot change the roster twice |
| crew-ops-api → MLflow | Breaker, 30 s open | Reads answer the last known model info; an approved promotion waits in the outbox until MLflow takes it | The approval is recorded before the alias moves |
| crew-ops-api and roster-service → Kafka | Transactional outbox, relay with an advisory lock: one sender at a time, in id order | Events wait in the table | A Kafka outage never fails an approval or loses an event |
| notification-service → crew channel | Breaker and bulkhead of 10 | Message stays PENDING; 6 tries, then UNDELIVERED for the duty officer | A provider outage does not burn the crew’s tries |
| Java → PostgreSQL | 2 s pool timeout | 503 with Retry-After: 5, readiness DOWN | Fail fast instead of hanging |
| Python → LLM | Two rounds of up to 3 tries with full jitter, breaker (5 failures, 30 s), bulkhead 16, 20 s timeout | NOTAM to the review queue; briefing from the template | Nothing is lost and nothing unchecked is published |
| Python → Redis | Breaker, 1 s timeout | Board stays, marked stale; keys and locks in process memory | The cache is never the only copy |
| notam-service → MongoDB | One breaker on connection errors | Fails fast, inside the gateway timeout | Clear errors instead of slow ones |
| briefing-service → MongoDB | 5 s time limit, no breaker | The briefing of that burst is not kept; the next facts write a new one | Not built yet |
| delay-forecaster → model registry | Retry, breaker, load timeout | The propagation baseline answers, marked as such | Forecasts keep coming while MLflow is down |
| risk-engine, recovery-solver, incoming | Load shedding: risk 32, solver 16 in flight | 429 with Retry-After, reads first; a solve is never shed | Solves are the work that matters in a storm |

- **Retries at one layer only.** The gateway retries GET; crew-ops-api retries the roster apply only with its idempotency key. 409 and 422 are answers, never failures.
- **Idempotency-Key (IETF draft 09)** on approve (required), reject, solve and NOTAM confirm or correct: the same key and body replay the first answer; another body gives 422. The unique key in ops.decision is the final guard, so a Redis outage only costs the fast path.
- **Breakers never fail a health check,** so an open breaker never restarts a pod. Breaker states are metrics, and an alert fires when one opens.
- **No saga, on purpose.** Applying a plan is one local transaction in roster-service: version check, legality guard, assignments, version bump and outbox row. The steps after it never need undoing: messages are retried and escalated, and a repeated approval sends the same option id and gets the first result. A compensating un-apply would itself be a roster change that needs the guard, adding risk rather than removing it.

Fig. 15 · Resilience and failure handling

![Resilience and failure handling (LLD-8)](diagrams/CrewOps-LLD-8-Resilience-and-failures.png)

## Security scans

CI scans the source tree at once and every image after the tests have passed; a finding fails the run, and nothing is pushed from CI. All tools run from pinned images, not third-party actions.

| Check | Tool | Fails when | Why this tool |
| --- | --- | --- | --- |
| Image contents | Syft 1.58.0 | — (SPDX and CycloneDX SBOMs kept as artifacts) | Lists every library and system package in each of the 8 images (the seven of a deployment and the orchestrator) |
| Image and dependency weaknesses | Grype 0.124.0 | A high or critical finding that has a fix | Free and current; Trivy was passed over after its releases carried credential-stealing code in March 2026 |
| Source dependencies | Grype on Maven, pip and npm | Same rule | Catches libraries that never reach an image |
| Console packages | npm audit | High or above | Cheap, and close to the code |
| Secrets | gitleaks 8.30.1 | Any secret in the tree or its history | Rules in `deploy/security/gitleaks.toml` |

To accept a finding for a while, it goes in `deploy/security/scan-exceptions.yaml` with a reason, an owner and an end date at most 90 days out. Grype ignore rules have no end date, so a small script (`check_ignores.py`) fails CI once the date has passed. In a cloud the registry’s own scanner stays on as a second look (ECR with Amazon Inspector on AWS).

## Load tests

k6 2.4.0 drives CrewOps through the api-gateway with Keycloak tokens, the way the console does (`tests/load/crewops.js`). CI runs the one-minute smoke; longer profiles are run by hand.

| Flow | Calls | Threshold (p95) |
| --- | --- | --- |
| Risk board | `GET /api/v1/risks`, sometimes `GET /api/v1/scenarios` | 500 ms (p99 1.5 s) |
| Forecast | `POST /forecast` for a four-leg rotation | 2 s |
| NOTAM | `POST /notams/parse` | 3 s |
| Recovery | Open a recovery request, wait for plans, approve the best as a second person | Plans within 60 s; approve 2 s |

Across all flows fewer than 1% of requests may fail and 99% of checks must pass; a 409 on an approval is expected and counted apart. Profiles: smoke (1 minute), normal (5 minutes), peak (ramps to 3 times normal over 10 minutes) and soak (1 hour). Why k6: scripts in JavaScript, thresholds that fail the run, and a JSON summary CI keeps; its InfluxDB and Prometheus outputs are deprecated in 2.4, so results are not streamed there. While a test runs, Grafana shows the gateway’s rate and latency, the breakers and the solver’s p95.

## Failure tests

Toxiproxy sits between a service and one dependency, cuts or slows that link, and the test checks both the degraded answer and the recovery. Why Toxiproxy: it runs in Docker and in Testcontainers with no cluster, so the same cuts run in `mvn verify`, in pytest and on the whole Compose stack.

| Test | Link cut or slowed | What must happen |
| --- | --- | --- |
| crew-ops-api (Java) | PostgreSQL cut | 503 with Retry-After in under 5 s, readiness DOWN, liveness UP, back after restore |
| crew-ops-api (Java) | Kafka cut | A rule-set approval and a scenario still succeed; events wait in ops.outbox\_event and reach Kafka after |
| crew-ops-api (Java) | PostgreSQL cut for 16 s while plans arrive | The plans are stored once it is back |
| crew-ops-api (Java) | roster-service + 3 s latency | Each call cut short by the time limit, then the breaker opens and answers 503 at once |
| roster-service (Java) | PostgreSQL cut | 503 fast, readiness DOWN, recovery |
| roster-service (Java) | PostgreSQL cut for 16 s while a rule set is approved | The rule set is activated once it is back |
| notification-service (Java) | Kafka cut | Held messages still go out; new roster changes go PENDING, then SENT once per crew |
| api-gateway (Java) | Redis cut | Requests pass and are counted; RateLimit headers return with Redis |
| Python services (5 tests) | Redis, MongoDB and the LLM cut or slowed | Stale board, fast failures, NOTAMs to review; breakers close again after |
| Whole stack (CI) | PostgreSQL, Kafka, Redis, MongoDB, LLM, one at a time | 503 DEGRADED and an open breaker, approvals through the outbox, NOTAMs to review, a stale board, then recovery |

The 8 Java and 5 Python tests ran for real on the build machine with `shopify/toxiproxy:2.1.4`; the whole-stack run (`tests/chaos/run_chaos.py`, Toxiproxy 2.13.0) runs in CI. The Helm chart also carries Chaos Mesh 2.8 experiments (pod kill, network partition, LLM delay) for test clusters, off by default.

## Central logs and alerts

Every service writes one JSON object per line with `trace_id`, `span_id` and `correlation_id`, and sends logs and traces over OTLP to one OpenTelemetry Collector. One collector means one place to drop personal fields and one pipeline for logs, metrics and traces.

| Signal | Path | Kept | Why |
| --- | --- | --- | --- |
| Logs | Services → OTel Collector 0.167.0 → Loki 3.7.11 (its `/otlp` endpoint); data stores, Keycloak and nginx from Docker’s log files | 7 days | Promtail reached end of life in March 2026; Loki links each line to its trace |
| Metrics | `/actuator/prometheus` and `/metrics` → Prometheus | Prometheus default | Breaker states, shed requests, Kafka lag, solver time |
| Traces | OTLP → collector → Jaeger | In memory locally | One trace per request across Java and Python; GenAI spans for model calls without prompt text |
| Alerts | Prometheus rules and Loki log rules → Alertmanager 0.35.1 → Mailpit 1.35.1 and a webhook | Repeat every 4 hours while firing | `page` alerts go at once by mail and webhook; `warn` alerts are grouped for 5 minutes |

Alerts: ServiceDown and HighServerErrorRate (page); CircuitBreakerOpen, KafkaConsumerLagHigh, RiskBoardStale, LlmReviewRateHigh, SolverSlow, DeadLettersGrowing, RateLimitFailOpen, ModelGateFailed (the gate runs in Airflow), ErrorLogBurst and LogsNotReachingLoki (warn). Mailpit is a local mailbox; real delivery needs your mail server and a Slack, Teams, PagerDuty or Opsgenie webhook. Spring Boot 4.2 does not attach the OpenTelemetry Logback appender, so it was added by hand (2.34.0-alpha). In a cloud the same signals can go to the managed services (CloudWatch, Azure Monitor, Cloud Logging) or to the chart’s own collector, Loki and Alertmanager.

Checked on the build machine: the logging containers healthy, a log line found in Loki by its `trace_id`, and a test alert delivered to Mailpit.

Fig. 16 · Checks, logs and alerts

![Checks, logs and alerts (HLD-8)](diagrams/CrewOps-HLD-8-Checks-and-logs.png)

## Newer patterns: added and left out

Each pattern was checked against the build on 23 December 2026 and kept only where it fixes a real gap here.

| Added | Maturity | Why here |
| --- | --- | --- |
| Kubernetes Gateway API in place of Ingress | Stable | Community Ingress NGINX stopped getting fixes in March 2026; Gateway API 1.5 is standard |
| Spring Cloud Gateway with Resilience4j breakers | Stable | One checked entry; Spring Framework 7 has retry and concurrency limits but no breaker |
| Prioritised load shedding | Stable idea, own code | An approval must never be refused while reads can wait |
| Transactional outbox in crew-ops-api | Stable | A Kafka send followed by a failed commit could announce a rule set with no recorded approval |
| IETF RateLimit (draft 12) and Idempotency-Key (draft 09) headers | Moving | Cheap to send and useful to clients; names may change before they become RFCs |
| Workload identity: Kubernetes token as Keycloak client login | Stable (Keycloak 26.6; Compose runs 26.4 and does not use it) | crew-ops-api reaches roster-service with no shared secret in a cluster |
| Grype and Syft; Loki through the collector | Stable | Replace Trivy (compromised in March 2026) and Promtail (end of life) |
| OpenTelemetry GenAI spans, version pinned | Moving | One trace format for model calls; pinned because the conventions are still in development |
| OWASP Top 10 for agentic applications as a checklist | Stable | The LLM review in `services/python/docs/llm-safety.md` |
| InferencePool, Istio ambient, Chaos Mesh | Stable | In the chart as switches, off by default: worth it with two or more vLLM replicas, many services needing mutual TLS, or a test cluster |

| Left out | Why not here |
| --- | --- |
| Saga or durable execution (DBOS, Temporal) | No multi-step change needs compensation; applying a plan is one local transaction |
| DPoP sender-constrained tokens | No money moves; bearer tokens over TLS are enough when the legality guard checks every roster change |
| Kafka share groups | Redpanda support is unconfirmed and there is no dead-letter support yet; our consumers are ordered and idempotent |
| Spring Modulith outbox | Both services already have a tested outbox table and relay |
| `@ConcurrencyLimit` for shedding | Caps one method and cannot tell an approval from a read |
| AI gateway (Agent Router) | One model behind one client; it earns its place with several providers or per-tenant spend |
| A2A, MCP and LangGraph | No agent calls another agent or a tool; each model call is one checked request |

## Build results

The graph model clearly beats the propagation baseline and ties gradient boosting; all tests pass with more than 99% line coverage in every part. Every number below was measured on the build machine.

**Delay forecast** on nycflights13 (2013 New York departures, CC0), test months Nov–Dec 2013 that no choice used. The target is departure delay; pinball loss is the mean over p10, p50 and p90, in minutes.

| Model | Pinball loss | p50 error (min) | 80% interval coverage |
| --- | --- | --- | --- |
| Graph neural network | 5.266 | 14.49 | 79.0% |
| Gradient boosting | 5.274 | 14.50 | 79.7% |
| Propagation baseline | 6.464 | 16.30 | 80.7% |

Against propagation the graph model is better by 1.20 minutes (95% interval −1.38 to −1.05). Against gradient boosting the gap is −0.008 minutes (95% interval −0.043 to +0.028): a tie. The promotion gate passed. Only New York departures are in the data, so the graph sees little of each aircraft’s day.

**Risk** on 20 simulated days, Brier score (lower is better): duty breach 0.01452 with Monte Carlo against 0.02089 for the propagation baseline; missed connection 0.00893 against 0.00991. The forecasts in this test are a stand-in from the simulator.

**Solver** on a simulated ATL thunderstorm with 16 and 22 crews at risk: 3 plans each time, proven optimal, in 0.68 to 0.74 seconds.

**NOTAM reading** was measured only with the rule-based stand-in on 300 synthetic NOTAMs (100% of fields right, 33.3% sent to review, most of them because the NOTAM limits the hours of each day). That is not a language model; no real model has run anywhere yet.

| Part | Tests | Line coverage |
| --- | --- | --- |
| Java: Spring Boot 4.2.1, Java 25, Spring Cloud 2026.0.1, Gateway 5.1.1, Resilience4j 2.4.0 | 315, 0 failures | 100% in every module |
| Python 3.13 | 596 passed, plus the real-LLM test that runs in CI only | 100% in every package (99.91% with branches) |
| Console | 62 | 99.8%; production build OK |

- **Run on the build machine:** the tests above; the Toxiproxy failure tests (8 Java, 5 Python) with `shopify/toxiproxy:2.1.4`; Compose config for every profile; the infrastructure and logging containers healthy; a log line found in Loki by `trace_id`; a test alert delivered to Mailpit.
- **CI only, not run here:** the kind install, Grype and Syft scans, gitleaks, full-stack chaos, end to end on the service images, image builds.
- **Run on the build machine, end to end:** the infrastructure in Compose and all eleven services as host processes (`tests/e2e/run_local.sh`), from the replay to an approved roster change.
- **Not done:** nothing is deployed to any cloud and no GPU was used.

## Testing

CI runs every layer below on each push, and the build fails below 99% line coverage in every Java module, in Python and in the console.

| Layer | Java | Python | What it proves |
| --- | --- | --- | --- |
| Unit | JUnit 5, Mockito, AssertJ | pytest | Each class and module behaves |
| Property-based | jqwik on the legality guard | Hypothesis on the rule compiler, solver and risk engine | Rules hold for thousands of generated rosters |
| Shared rule fixtures | The guard runs `rules/fixtures/*.json` | The compiler runs the same files | Java and Python give the same verdict on every case |
| Contract | Schema checks on produced and consumed events | Same schemas through Pydantic | Both languages agree on every topic and API |
| Integration | Testcontainers 2.0: PostgreSQL, MongoDB, Redis, Kafka | testcontainers-python, same images | Real databases and Kafka, no mocks |
| Architecture | ArchUnit layer and dependency rules | import-linter | Controllers never reach repositories directly; ML code never imports web code |
| ML | - | Tiny-data training, backtest gate, calibration, no crossing quantiles | A worse model cannot be promoted |
| LLM | - | Rule-based stand-in in unit tests; the real Qwen2.5-0.5B on CPU in a weekly GitHub Actions job | Parsing and grounding hold with a real model |
| End to end | - | `replay_day` through Docker Compose, then through Helm in kind | A storm day produces risks, plans, an approval, a roster change and messages |
| Load | k6 2.4.0 through the gateway: board reads, forecasts, NOTAMs and the recovery flow | Solver timing on a simulated storm (ml/results) | Solve p95 under 60 seconds; console reads stay fast |
| Security | Spring Security tests; Syft and Grype on the images and Maven dependencies | Grype on pip dependencies; gitleaks for secrets; npm audit for the console | Roles and four-eyes rules hold; no known critical issues |
| Infra | - | `helm lint`, kubeconform, `terraform validate` for 3 clouds, chart installed in kind, Grype | Manifests and Terraform are valid without spending money |
| Failure | 8 Toxiproxy tests (\*FailureIT): PostgreSQL, Kafka and Redis cut, roster-service slowed | 5 Toxiproxy tests: Redis, MongoDB and the LLM cut or slowed; full-stack chaos run in CI | Each degraded answer is the planned one, and each service recovers |

## What runs without a GPU

Everything except the large LLM runs on CPU, and I checked the riskiest part on the cloud computer I work on: with Python 3.13, PyTorch 2.15.0 and PyTorch Geometric 2.8.1, a test graph model over 3,000 legs ran a forward pass and 20 training steps in 0.3 seconds, 2,000 Monte Carlo paths over 3,000 legs took 0.22 seconds in NumPy, and OR-Tools CP-SAT solved a 40-crew, 25-leg assignment to optimal in 0.07 seconds. These are toy sizes, so the real sizes will be measured in the load test.

| Part | On my cloud computer (4 CPUs, no GPU) | In GitHub Actions CI (CPU) | Needs a GPU |
| --- | --- | --- | --- |
| All Java services, tests, Testcontainers | Yes | Yes | No |
| ingest, graph-builder, risk-engine, recovery-solver | Yes | Yes | No |
| Delay GNN training | Yes, on one to three months of data and a few hubs | Yes, on a tiny sample | Multi-season training at full size |
| Delay GNN serving | Yes | Yes | No |
| Baselines, calibration, backtests, Ray Tune (small search) | Yes | Yes | No |
| LLM: Qwen2.5-0.5B on CPU | No: this computer cannot reach Hugging Face, so here the LLM tests use a rule-based stand-in | Yes, as in Corridor Router’s CI | No |
| LLM: Qwen2.5-7B on vLLM | No | No | Yes, and only after your yes, since a GPU costs money |
| Docker Compose stack, Helm in kind | Compose yes; kind runs in CI | Yes | No |
| Terraform for 3 clouds | Validated in CI only | `fmt` and `validate` | Nothing is applied |

So the README shows real numbers for the GNN, baselines, calibration, Monte Carlo, solver, and it says plainly that no language model has run here yet (the small model runs only in a weekly CI job) and that the 7B model’s quality is untested until a GPU is switched on.

## Build order

Each step ends with green CI, so the project is showable at every step. Steps 1 to 11 are built, and the README with results and diagrams is written; publishing waits for your yes.

1. **Skeleton and contracts:** folder layout, JSON Schemas for every topic and API, Docker Compose with PostgreSQL, MongoDB, Redis, Redpanda and MinIO, CI with coverage gates.
2. **Data:** BTS and METAR loaders, the replay feed, airports, the crew and pairing generator, the Part 117 rule set and its fixtures.
3. **Rules twice:** the Java legality guard in roster-service and the Python rule compiler, both passing the shared fixtures.
4. **Graph and baselines:** graph-builder, the propagation baseline and the quantile gradient-boosting baseline, with the first backtest.
5. **Delay GNN:** training, Ray Tune, conformal calibration, MLflow registry and the promotion gate.
6. **Risk engine:** Monte Carlo, breach scoring, the Redis risk board.
7. **Solver:** CP-SAT recovery, plan ranking, the 60-second deadline.
8. **Decide and act:** crew-ops-api with Keycloak and four-eyes approvals, roster-service apply, notification-service with the outbox, and the console.
9. **LLM parts:** notam-service and briefing-service with the CPU model, the labelled NOTAM set and the grounding check.
10. **Cache and observability:** the Redis keys, fallbacks, OpenTelemetry, Prometheus and Grafana dashboards.
11. **Platform:** images, the Helm chart in kind, Terraform for AWS, Azure and Google Cloud (validated only), deployment guides and the services table.
12. **Publish:** README with results and diagrams, then your portfolio site, GitHub profile and master sheet, once you say yes.
