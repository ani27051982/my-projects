# CrewOps: design (HLD and LLD)

Dec 23, 2026 · @Animesh Kumar

CrewOps predicts how one late flight spreads through aircraft and crew connections, finds crews that will break a duty limit, and proposes legal recovery plans for a controller to approve. It is built on Java 25 and Spring Boot 4.2 for the parts that change rosters, and on Python 3.13 for everything that learns, predicts, simulates, optimises or reads text: 9 of its 12 services are Python, and a React console sits on top.

Folder: `aviation/crewops/` in my-projects. Status: designed, not built. Nothing is built until you say go.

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

Python runs the whole live prediction path, not only training: it ingests the feeds, builds the network graph, serves the delay model, runs the simulation, solves the recovery problem and calls the LLM. Java runs the three services that change what people do: rosters, approvals and crew messages.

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
| 9 | orchestrator | Python | Airflow DAGs for ingest, nightly backtests, retraining and drift checks | Airflow pipelines are written in Python |
| 10 | crew-ops-api | Java | Console API, scenarios, approvals, separation of duties, audit, live updates | Spring Security, transactions and a typed audit trail |
| 11 | roster-service | Java | The sandbox roster, version checks and the independent legality guard | Strict types and transactions where a mistake changes someone’s working day |
| 12 | notification-service | Java | Crew messages, acknowledgements, retries through an outbox | Reliable delivery with Spring Kafka and the transactional outbox |
| - | ops-console | TypeScript | React and deck.gl map, risk timeline, plan comparison | The browser |
| - | vllm-server | Third party | Serves the LLM on a GPU; a small CPU model stands in locally | The fastest open serving engine |

## HLD: architecture, data flow, data and cache

Every 15 minutes the graph-builder turns live flight state into a graph snapshot, the delay model scores it, and the risk engine finds crews in danger. Crews above the risk threshold open a scenario, the solver returns three ranked plans within 60 seconds, and a controller approves one. The roster changes only if the Java legality guard agrees and the roster version has not moved.

Fig. 1 · Architecture

*Image: CrewOps architecture*

### Data flow and events

Services hand work to each other only through Kafka, so any service can restart without losing a cycle. Every topic has a JSON Schema in `contracts/`, checked in CI from both Java and Python.

| Topic | Key | Producer | Consumers | Holds |
| --- | --- | --- | --- | --- |
| `flight.status.v1` | leg id | ingest-service | graph-builder | Scheduled, estimated and actual times |
| `wx.observation.v1` | ICAO code | ingest-service | graph-builder | Decoded METAR and TAF fields |
| `notam.raw.v1` | NOTAM id | ingest-service | notam-service | Original NOTAM text |
| `notam.parsed.v1` | ICAO code | notam-service | graph-builder | Validated restriction |
| `network.snapshot.v1` | run id | graph-builder | delay-forecaster | Lake path of the snapshot |
| `delay.forecast.v1` | run id | delay-forecaster | risk-engine | p10, p50, p90 per leg and horizon |
| `risk.items.v1` | crew id | risk-engine | crew-ops-api | Crews above the threshold |
| `recovery.requested.v1` | scenario id | crew-ops-api | recovery-solver | Risk cluster and deadline |
| `recovery.options.v1` | scenario id | recovery-solver | crew-ops-api | Ranked plans |
| `roster.changed.v1` | crew id | roster-service (outbox) | notification-service, recovery-solver | Committed change and version |
| `rules.changed.v1` | rule set id | crew-ops-api | roster-service, recovery-solver | New rule-set version |
| `briefing.ready.v1` | shift id | briefing-service | crew-ops-api | Briefing id and version |

Every consumer is idempotent: it stores the last event id it handled per key and skips repeats. Failed messages go to a `.dlq` topic with the error, and a dashboard counts them.

Fig. 2 · One 15-minute cycle

*Image: One 15-minute cycle*

### Databases

Each store holds one kind of data, and no two services write the same table.

| Store | Holds | Written by | Why this store |
| --- | --- | --- | --- |
| PostgreSQL 17 | Airports, flight legs, flight status (monthly partitions), predictions (daily partitions), crews, pairings, assignments, duty rules, risks, scenarios, options, decisions, audit, outbox | Each table has one owning service | Foreign keys and transactions for rosters; partitions keep the time series fast |
| MongoDB 8 | `notams`, `briefings`, `llm_calls`, `crew_messages` | notam-service, briefing-service, notification-service | Each NOTAM arrives in a different shape; briefings are versioned documents with their sources |
| Redis | Risk board, duty totals, parsed NOTAMs, idempotency keys, solve locks | See the cache strategy | Sub-millisecond reads for data read many times per cycle |
| Kafka | The topics above, 7-day retention | All services | Replayable hand-offs |
| Object storage | Raw BTS and METAR files, curated Parquet, graph snapshots, MLflow models, backtest reports | ingest-service, graph-builder, ml-pipeline | Cheap, versioned history for training and replays |

MongoDB is the easiest piece to remove: the four collections become JSONB tables in PostgreSQL, and only the two LLM services and the notification service change.

Fig. 3 · What each store holds

*Image: What each store holds*

### Cache strategy

The cache serves reads that repeat inside one 15-minute cycle. It never holds the only copy of anything, and it never decides whether a roster change is legal.

| Key | Pattern | Writer | Readers | Lifetime and invalidation |
| --- | --- | --- | --- | --- |
| `risk:board:{runId}` and `risk:latest` | Write-through per run, pointer swap | risk-engine | crew-ops-api, console | 2 hours; a new run moves the pointer, so readers never see half a board |
| `crew:duty:{crewId}` | Cache-aside | roster-service | recovery-solver, crew-ops-api | 24 hours; rewritten after every committed change; rebuilt from PostgreSQL on a miss |
| `notam:parsed:{hash}` | Read-through on text + prompt version + model version | notam-service | notam-service | 7 days; a new prompt or model version changes the hash |
| `idem:{key}` | SET NX | crew-ops-api | crew-ops-api | 24 hours; the unique constraint in PostgreSQL is the final guard |
| `lock:solve:{clusterId}` | Lock with a token | recovery-solver | recovery-solver | 90 seconds; the scenario version in PostgreSQL fences a late writer |
| Compiled duty rules | In-process (Caffeine in Java, LRU in Python) | Each service | Each service | Evicted by `rules.changed.v1` |

Stampedes are avoided with one rebuild per key behind a short lock, and every TTL gets up to 10% random jitter. If Redis is down, every reader falls back to PostgreSQL and the cycle still completes, only slower; an alert fires.

Fig. 4 · Cache strategy

*Image: Cache strategy*

## AI and ML

Five parts learn or generate; the solver is optimisation, not ML, because legality must be exact. Each learned part has a simpler baseline it must beat, and a test that can fail.

| Part | Method | Inputs | Output | How it is evaluated | Pass mark |
| --- | --- | --- | --- | --- | --- |
| Delay forecast | Heterogeneous graph neural network: GATv2 layers over legs, airports and aircraft, a GRU memory per airport, quantile heads | Schedule, inbound delay, turn slack, weather by airport-hour, NOTAM flags, hour and weekday | p10, p50, p90 delay per leg at 2, 4 and 6 hours | Pinball loss and p50 error on later months the model never saw | Beats both baselines on every horizon |
| Baseline 1 | Propagation: inbound delay minus turn slack, pushed along each aircraft’s rotation | Same snapshot | One number per leg | Same backtest | Reference |
| Baseline 2 | Quantile gradient boosting (scikit-learn HistGradientBoostingRegressor) on tabular features | Same features, no graph | p10, p50, p90 | Same backtest | Reference |
| Calibration | Split conformal adjustment per horizon | Calibration month | Wider or narrower p10 to p90 | Share of actual delays inside p10 to p90 | 75 to 85% |
| Breach risk | Monte Carlo: 2,000 delay paths with a shared shock per airport and hour, pushed through rotations and crew connections | Calibrated quantiles, pairings, duty totals | Chance of a duty breach and of a missed connection per crew | Brier score and a reliability curve on replayed days | Better Brier score than the propagation baseline |
| NOTAM reading | LLM with JSON-schema structured output, then code checks | NOTAM text | Airport, runway, time window, capacity effect, confidence | Field-level F1 and exact time windows on 300 hand-labelled NOTAMs | F1 0.90 or better; anything unsure goes to a person |
| Briefings | LLM writes from a fixed fact sheet | Risks, plans, NOTAMs, weather | Shift briefing and crew messages | Grounding check: every number and flight must appear in the facts | 100% grounded, or the text is regenerated or replaced by a template |

**Models used.** The GNN is ours. The LLM is an open model with an Apache 2.0 licence: Qwen2.5-7B-Instruct on vLLM when a GPU is switched on, and Qwen2.5-0.5B-Instruct on CPU through Hugging Face transformers for local runs and CI. Both sit behind the same OpenAI-compatible client, so switching is configuration.

### MLOps

- **Training:** a Ray job trains the GNN and both baselines on the same months, and Ray Tune searches layer sizes, learning rate and dropout on validation pinball loss.
- **Tracking:** every run logs its data window, code version, metrics and a backtest report to MLflow.
- **Promotion:** a model that passes the gate gets the `candidate` alias, scores in shadow beside the `champion` for 7 replayed days, and moves to `champion` only after the ML owner approves in the console. The approval is audited.
- **Monitoring:** live coverage of p10 to p90, p50 error once actual times arrive, and weekly feature drift (population stability index). Coverage outside 70 to 90% for a day raises an alert and can roll back to the previous champion.
- **Reproducibility:** fixed seeds for Monte Carlo and training, locked dependencies with uv, and snapshot paths stored with every prediction run.

Fig. 5 · ML pipeline and promotion gate

*Image: ML pipeline and promotion gate*

Fig. 6 · Sequence: model promotion

*Image: Model promotion sequence*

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
| NOTAMs | Our generator, using the ICAO NOTAM format, plus 300 hand-labelled examples | Text with a known correct reading | Ours | LLM tests and evaluation |
| LLM | [Qwen2.5-7B-Instruct and Qwen2.5-0.5B-Instruct](https://qwenlm.github.io/blog/qwen2.5-llm) | NOTAM reading and briefings | Apache 2.0 | GPU and CPU paths |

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
| Kafka | Amazon MSK with IAM auth | Azure Event Hubs (Kafka endpoint) | Managed Service for Apache Kafka |
| Object storage | Amazon S3 | Azure Blob Storage | Cloud Storage |
| Images | Amazon ECR, scan on push | Azure Container Registry | Artifact Registry |
| Secrets | Secrets Manager with External Secrets Operator | Key Vault with the Secrets Store CSI driver | Secret Manager with External Secrets Operator |
| Pod identity | EKS Pod Identity | Microsoft Entra Workload ID | GKE Workload Identity |
| Airflow | Amazon MWAA, or Airflow on EKS | Airflow on AKS with the official Helm chart | Cloud Composer, or Airflow on GKE |
| Ingress and TLS | ALB through the Load Balancer Controller, ACM, AWS WAF | Application Gateway for Containers | GKE Gateway, Google-managed certificates, Cloud Armor |
| Console files | S3 and CloudFront | Blob Storage static website with Front Door | Cloud Storage with Cloud CDN |
| Monitoring | Managed Prometheus, Managed Grafana, X-Ray | Azure Monitor managed Prometheus, Managed Grafana, Application Insights | Managed Service for Prometheus, Cloud Trace, Grafana |
| Sign-in | Keycloak on EKS, or Amazon Cognito | Keycloak on AKS, or Microsoft Entra ID | Keycloak on GKE, or Identity Platform |

**Why MongoDB Atlas rather than each cloud’s own MongoDB-compatible service:** Amazon DocumentDB, Azure Cosmos DB for MongoDB and Firestore’s MongoDB compatibility each implement part of the MongoDB API, so tests that pass on MongoDB 8 locally could fail in the cloud. Atlas runs the same MongoDB on all three clouds.

**Environments:** `dev` uses one zone, no high availability and zero GPU nodes; `prod` uses three zones, Multi-AZ PostgreSQL, a three-node Atlas cluster and one GPU node. The README will give a step-by-step guide per cloud and the main cost drivers, as Corridor Router’s does.

Fig. 7 · CrewOps on AWS

*Image: CrewOps on AWS*

## Docker and Kubernetes

Every service ships as one small, non-root image, and one Helm chart deploys them all; Docker Compose runs the same images on a laptop.

### Images

| Image | Base and build | Notes |
| --- | --- | --- |
| Java services (3) | Multi-stage: Maven 3.9 on Eclipse Temurin 25 JDK, then Temurin 25 JRE | Spring Boot layered jar; runs as user 10001; optional AOT cache for faster start, kept only if a test shows it helps |
| Python services (7 long-running) | Multi-stage: `python:3.13-slim`, dependencies installed with `uv sync --frozen` from `uv.lock` | CPU PyTorch wheel for forecaster and graph-builder; runs as user 10001; read-only root file system |
| ml-pipeline | `python:3.13-slim` for CPU runs; a CUDA variant built from the same lock file | Used by Ray jobs and Airflow tasks |
| vllm-server | The official `vllm/vllm-openai` image, version pinned | Only on the GPU pool |
| ops-console | Node 22 build, then an unprivileged nginx image serving static files | Config injected at start |

All images get an SBOM and a Trivy scan in CI, and builds fail on critical findings with a fix available.

### Docker Compose (local)

`docker compose up` starts PostgreSQL 17, MongoDB 8, Redis, Redpanda (Kafka API), MinIO (S3 API), Keycloak, MLflow, the OpenTelemetry Collector, Jaeger, Prometheus, Grafana and all 12 services. A `replay` profile plays one recorded disruption day at 10 times speed; a `gpu` profile adds vLLM.

### Kubernetes

| Concern | Design |
| --- | --- |
| Packaging | One umbrella Helm chart, a subchart per service; `values-aws.yaml`, `values-azure.yaml`, `values-gcp.yaml`, `values-kind.yaml` |
| Namespaces | `crewops-app` (Java, console), `crewops-ml` (Python services, Ray, Airflow), `crewops-llm` (vLLM) |
| Node pools | Java pool, Python pool, batch pool with spot nodes, GPU pool tainted `nvidia.com/gpu` and starting at 0 nodes |
| Scaling | HPA on CPU for crew-ops-api; KEDA on Kafka consumer lag for ingest, graph-builder, risk-engine and the solver; solver pods take one solve each |
| Availability | 2 or more replicas for every live service, PodDisruptionBudgets, topology spread across zones |
| Probes | Spring Boot liveness and readiness groups; FastAPI `/health/live` and `/health/ready`, ready only once models and rules are loaded |
| Security | Pod Security Standard `restricted`, default-deny NetworkPolicies with only the listed flows allowed, no service-account token unless needed |
| Secrets | External Secrets Operator or the Key Vault CSI driver; nothing secret in values files |
| Batch | Airflow with the KubernetesExecutor; KubeRay RayJob for training and tuning |
| Releases | Rolling updates with `maxUnavailable: 0`; model changes go through MLflow aliases, not image tags |
| Local check | CI installs the chart in kind with `values-kind.yaml` and replays a short disruption through it |

Fig. 8 · Kubernetes layout

*Image: Kubernetes layout*

## LLD: every service

Each service below lists what someone needs to start coding it. Shared rules: every event and API body has a schema in `contracts/`; every service exports OpenTelemetry traces and Prometheus metrics; every Python service is FastAPI with Pydantic models and every Java service is Spring Boot 4.2 on virtual threads; configuration comes from environment variables with safe defaults for Compose.

Fig. 9 · Java services, classes

*Image: Java services classes*

Fig. 10 · Python prediction and solving, modules

*Image: Python prediction and solving modules*

Fig. 11 · LLM services, modules

*Image: LLM services modules*

Fig. 12 · PostgreSQL data model

*Image: PostgreSQL data model*

Fig. 13 · Sequence: disruption recovery

*Image: Disruption recovery sequence*

Fig. 14 · Sequence: NOTAM to model feature

*Image: NOTAM to model feature sequence*

### Folder layout

```
aviation/crewops/
├── README.md
├── contracts/                 # JSON Schemas for every topic and API, shared by Java and Python
├── rules/                     # duty-rule sets (part117.json) and shared fixtures
├── services/
│   ├── java/                  # Maven multi-module, Java 25, Spring Boot 4.2
│   │   ├── crew-ops-api/
│   │   ├── roster-service/
│   │   └── notification-service/
│   └── python/                # one uv workspace, Python 3.13
│       ├── crewops_common/    # schemas, Kafka, config, telemetry
│       ├── ingest/  notam/  graph_builder/  forecaster/
│       └── risk/  solver/  briefing/
├── ml/                        # datasets, models, training, tuning, backtests, gate
├── orchestration/dags/        # Airflow DAGs
├── frontend/                  # React + deck.gl console
├── deploy/
│   ├── compose/               # docker-compose.yml and profiles
│   ├── helm/crewops/          # umbrella chart and values per cloud
│   └── terraform/{aws,azure,gcp}/
├── docs/                      # HLD, LLD, model card, rules, cloud guides
└── tests/e2e/                 # replay_day end-to-end checks
```

### 1. ingest-service (Python)

- **Does:** replays BTS months as a live feed at a chosen speed, polls METAR and TAF, splits NOTAM text, and lands every raw file in the lake.
- **API:** `POST /replay {month, speed, start}`, `GET /replay/status`, `POST /replay/stop`.
- **Events out:** `flight.status.v1`, `wx.observation.v1`, `notam.raw.v1`.
- **Data:** writes `flight_leg` and `flight_status` (partitioned by month; index on `(leg_id, observed_at DESC)`), and `raw/` and `curated/` Parquet in object storage.
- **Modules:** `bts_loader` (Polars, column types fixed), `metar_decoder`, `replay_clock`, `producer` (confluent-kafka, idempotent producer).
- **Failures:** a bad row goes to a quarantine file with the reason; the weather API’s 429 triggers back-off within its 100 requests a minute; replay resumes from its last offset after a restart.
- **Config:** `REPLAY_SPEED`, `AIRPORTS`, `KAFKA_BOOTSTRAP`, `LAKE_URI`.
- **Scaling:** one replay leader (a Kubernetes Lease), weather pollers sharded by airport.
- **Tests:** loader on a 1,000-row sample with known answers; replay ordering; contract tests on every event.

### 2. notam-service (Python)

- **Does:** turns NOTAM text into a validated restriction, or sends it to a person.
- **API:** `GET /notams?icao=&status=`, `POST /notams/{id}/confirm`, `POST /notams/{id}/correct`.
- **Events:** in `notam.raw.v1`; out `notam.parsed.v1`.
- **Data:** MongoDB `notams` (indexes: unique `notam_id`; `(icao, valid_from)`; `status`) and `llm_calls` (TTL index, 30 days); Redis `notam:parsed:{hash}`.
- **Modules:** `NotamSchema` (Pydantic), `LlmClient` (OpenAI-compatible, vLLM or CPU model), `NotamValidator` (ICAO code exists, runway belongs to the airport, window inside the NOTAM’s validity), `ReviewQueue`.
- **Flow:** cache lookup, LLM with the JSON schema, validation, save, publish or queue for review.
- **Failures:** LLM timeout after 20 seconds, two retries, then the NOTAM is queued for review; it is never dropped.
- **Config:** `LLM_BASE_URL`, `LLM_MODEL`, `PROMPT_VERSION`, `CONFIDENCE_MIN=0.8`.
- **Scaling:** stateless; batches of 16 NOTAMs per LLM call.
- **Tests:** the 300 labelled NOTAMs with a recorded fake LLM in unit tests; the real CPU model in CI; F1 gate 0.90.

### 3. graph-builder (Python)

- **Does:** keeps live state for every leg and, every 15 minutes, writes a graph snapshot.
- **Events:** in `flight.status.v1`, `wx.observation.v1`, `notam.parsed.v1`, `roster.changed.v1`; out `network.snapshot.v1`.
- **Data:** in-memory leg state rebuilt from PostgreSQL on start; snapshots as Parquet plus a PyTorch Geometric `HeteroData` file in the lake.
- **Modules:** `LegState`, `SnapshotBuilder` (node types: leg, airport, aircraft; edge types: rotation, crew connection, departs, arrives), `FeatureEncoder` (shared with training, so features match exactly).
- **Failures:** a snapshot is published only after it is fully written; a missed cycle is logged and the next one carries on.
- **Config:** `SNAPSHOT_EVERY=15m`, `HORIZON_HOURS=6`.
- **Scaling:** one active builder per region (Lease); the target is under 30 seconds per snapshot for a full US day, measured in the load test.
- **Tests:** rotation and crew edges on a hand-built day; the same encoder output in training and serving.

### 4. delay-forecaster (Python)

- **Does:** loads the champion model and returns calibrated delay ranges for every leg in a snapshot.
- **API:** `POST /predict {run_id}`, `GET /model` (version and alias).
- **Events:** in `network.snapshot.v1`; out `delay.forecast.v1`.
- **Data:** writes `delay_prediction` (partitioned by day; primary key `(run_id, leg_id, horizon)`), and `model_run`.
- **Modules:** `ModelLoader` (MLflow `models:/delay-gnn@champion`), `DelayGNN`, `ConformalAdjuster`, `ShadowScorer` (runs the candidate beside the champion).
- **Failures:** if the model cannot load, the service stays not-ready and the propagation baseline answers instead, marked as such.
- **Config:** `MODEL_URI`, `SHADOW_MODEL_URI`, `DEVICE=cpu`.
- **Scaling:** CPU by default; a GPU is optional.
- **Tests:** a fixed snapshot gives fixed outputs (seeded); quantiles never cross after adjustment.

### 5. risk-engine (Python)

- **Does:** turns delay ranges into each crew’s chance of a duty breach or a missed connection.
- **Events:** in `delay.forecast.v1`; out `risk.items.v1`.
- **Data:** writes `risk_item` (index on `(run_id, probability DESC)`), Redis `risk:board:{runId}` and `risk:latest`.
- **Modules:** `PathSampler` (2,000 paths, shared airport-hour shocks, seeded by run id), `Propagator` (minimum turn time per airport), `BreachScorer` (rules from the compiled rule set), `RiskPublisher` (threshold 0.3; groups crews that share legs into clusters).
- **Failures:** a run that misses its 3-minute budget publishes nothing and the previous board stays, flagged as stale.
- **Config:** `PATHS=2000`, `RISK_THRESHOLD=0.3`.
- **Scaling:** KEDA on consumer lag; work split by airport cluster.
- **Tests:** property tests that probabilities lie in 0 to 1 and grow with delay; reliability on replayed days.

### 6. recovery-solver (Python)

- **Does:** compiles duty rules into CP-SAT constraints and returns up to three distinct legal plans within the deadline.
- **Events:** in `recovery.requested.v1`, `rules.changed.v1`, `roster.changed.v1`; out `recovery.options.v1`.
- **Data:** reads rules, pairings and assignments from PostgreSQL, duty totals from Redis; writes `recovery_option` rows.
- **Modules:** `RuleCompiler` (JSON rule set to constraints, schema-checked), `RecoveryModel` (moves: swap, reserve call-out, deadhead, cancel), `PlanRanker` (cost, robustness from Monte Carlo samples, number of crews changed), `SolveWorker` (Redis lock per cluster, deadline 60 seconds).
- **Failures:** no feasible plan returns an explicit “no legal plan” with the binding rules; a timeout returns the best plans found so far, marked as not proven optimal.
- **Config:** `SOLVE_DEADLINE=60s`, `MAX_PLANS=3`, `WORKERS=8`.
- **Scaling:** one solve per pod; KEDA adds pods as requests queue.
- **Tests:** Hypothesis-generated rosters where every returned plan must pass the Java guard’s rule fixtures; solve time on replayed days.

### 7. briefing-service (Python)

- **Does:** writes the shift briefing and crew message text from a fixed fact sheet.
- **API:** `POST /briefings {shift_id}`, `GET /briefings/{id}?version=`.
- **Events:** out `briefing.ready.v1`.
- **Data:** MongoDB `briefings` (unique `(shift_id, version)`) and `crew_messages`.
- **Modules:** `FactSheet`, `BriefingWriter`, `GroundingCheck`, `BriefingStore`.
- **Failures:** a draft that fails the grounding check is regenerated once, then replaced by a plain template filled from the facts.
- **Tests:** a briefing that invents a number must fail; template fallback path.

### 8. ml-pipeline (Python)

- **Does:** builds datasets, trains and tunes models, calibrates, backtests and registers them.
- **Entry points:** `crewops-ml build-dataset`, `train`, `tune`, `backtest`, `register` (Typer CLI, run by Airflow or by hand).
- **Data:** reads curated Parquet; writes MLflow runs, models and reports.
- **Tests:** a tiny dataset trains in under a minute on CPU in CI; the gate rejects a model that is worse than a baseline.

### 9. orchestrator (Python)

- **DAGs:** `ingest_month`, `build_features`, `nightly_backtest`, `weekly_retrain`, `drift_check`, `replay_day`.
- **Rules:** every task is idempotent by run date; retries 3 times; failures alert.
- **Tests:** DAG import test and a dry run of each DAG in CI.

### 10. crew-ops-api (Java 25, Spring Boot 4.2)

- **Does:** the console’s API: risks, scenarios, approvals with four-eyes rules, rule-set approvals, model promotions, audit.
- **API:** `GET /api/v1/risks`, `GET /api/v1/scenarios/{id}`, `POST /api/v1/scenarios/{id}/approve` (header `Idempotency-Key`), `POST /api/v1/rule-sets/{id}/approve`, `POST /api/v1/models/{name}/promote`, `GET /api/v1/stream` (server-sent events).
- **Security:** Keycloak OAuth2 resource server; roles controller, scheduler, viewer, rules-owner, ml-owner; the person who requests a change cannot approve it.
- **Data:** owns `scenario`, `decision` (unique `idempotency_key`) and `audit_event` (append-only, each row hashes the previous one).
- **Classes:** `ScenarioController`, `ScenarioService`, `RiskBoardReader`, `AuditLog`, `RecoveryRequestPublisher`.
- **Failures:** a repeated approval returns the first result; if roster-service answers 409, the scenario stays open and the console offers a re-solve.
- **Tests:** MockMvc with Spring Security tests, Testcontainers for PostgreSQL, Redis and Kafka, ArchUnit layer rules.

### 11. roster-service (Java 25, Spring Boot 4.2)

- **Does:** owns the sandbox roster and its version, and applies a change only after the legality guard passes.
- **API:** `POST /rosters/apply {option_id, expected_version}`, `GET /crews/{id}/duty`, `GET /rosters/version` (ETag).
- **Data:** owns `crew_member`, `pairing`, `assignment` (unique `(crew_id, valid_from)`; index on `(pairing_id)`), `duty_rule`, `outbox_event`; Redis `crew:duty:{crewId}`.
- **Classes:** `RosterChange` (sealed: `Swap`, `Reserve`, `Deadhead`, `Cancel`, all records), `LegalityGuard`, `DutyTotals`, `RosterRepository`.
- **Flow:** one transaction: check version, run the guard, write assignments, bump the version, write the outbox row.
- **Failures:** version moved returns 409 with the new version; any guard violation returns 422 with the rule codes.
- **Tests:** the shared rule fixtures that the Python compiler also runs (same inputs, same verdicts); jqwik property tests; Testcontainers.

### 12. notification-service (Java 25, Spring Boot 4.2)

- **Does:** sends each affected crew a message and tracks acknowledgements.
- **API:** `POST /acks/{messageId}`, `GET /messages?crewId=`.
- **Events:** in `roster.changed.v1`, `briefing.ready.v1`.
- **Classes:** `ChangeListener`, `MessageComposer`, `OutboxRelay`, `AckTracker`.
- **Failures:** exponential back-off for 6 tries, then the duty officer sees the message as undelivered; no acknowledgement after 30 minutes escalates.
- **Tests:** outbox relay at-least-once with duplicate suppression; escalation timer.

### ops-console (TypeScript)

React with deck.gl: a network map coloured by risk, a timeline of risks for the next 6 hours, side-by-side plan comparison, NOTAM review, rule-set and model approvals. Tested with Vitest and Playwright against the Compose stack.

## Testing

CI runs every layer below on each push, and the build fails below 90% line coverage in Java and in Python, as in your other projects.

| Layer | Java | Python | What it proves |
| --- | --- | --- | --- |
| Unit | JUnit 5, Mockito, AssertJ | pytest | Each class and module behaves |
| Property-based | jqwik on the legality guard | Hypothesis on the rule compiler, solver and risk engine | Rules hold for thousands of generated rosters |
| Shared rule fixtures | The guard runs `rules/fixtures/*.json` | The compiler runs the same files | Java and Python give the same verdict on every case |
| Contract | Schema checks on produced and consumed events | Same schemas through Pydantic | Both languages agree on every topic and API |
| Integration | Testcontainers 2.0: PostgreSQL, MongoDB, Redis, Kafka | testcontainers-python, same images | Real databases and Kafka, no mocks |
| Architecture | ArchUnit layer and dependency rules | import-linter | Controllers never reach repositories directly; ML code never imports web code |
| ML | - | Tiny-data training, backtest gate, calibration, no crossing quantiles | A worse model cannot be promoted |
| LLM | - | Recorded fake LLM in unit tests; the real Qwen2.5-0.5B on CPU in GitHub Actions | Parsing and grounding hold with a real model |
| End to end | - | `replay_day` through Docker Compose, then through Helm in kind | A storm day produces risks, plans, an approval, a roster change and messages |
| Load | Gatling on the approval API | Locust on the forecaster; solver timing on replayed days | Solve p95 under 60 seconds; console reads stay fast |
| Security | Spring Security tests, OWASP dependency check | pip-audit, Bandit | Roles and four-eyes rules hold; no known critical issues |
| Infra | - | `helm lint`, kubeconform, `terraform validate` for 3 clouds, Trivy | Manifests and Terraform are valid without spending money |

## What runs without a GPU

Everything except the large LLM runs on CPU, and I checked the riskiest part on the cloud computer I work on: with Python 3.13, PyTorch 2.15.0 and PyTorch Geometric 2.8.1, a test graph model over 3,000 legs ran a forward pass and 20 training steps in 0.3 seconds, 2,000 Monte Carlo paths over 3,000 legs took 0.22 seconds in NumPy, and OR-Tools CP-SAT solved a 40-crew, 25-leg assignment to optimal in 0.07 seconds. These are toy sizes, so the real sizes will be measured in the load test.

| Part | On my cloud computer (4 CPUs, no GPU) | In GitHub Actions CI (CPU) | Needs a GPU |
| --- | --- | --- | --- |
| All Java services, tests, Testcontainers | Yes | Yes | No |
| ingest, graph-builder, risk-engine, recovery-solver | Yes | Yes | No |
| Delay GNN training | Yes, on one to three months of data and a few hubs | Yes, on a tiny sample | Multi-season training at full size |
| Delay GNN serving | Yes | Yes | No |
| Baselines, calibration, backtests, Ray Tune (small search) | Yes | Yes | No |
| LLM: Qwen2.5-0.5B on CPU | No: this computer cannot reach Hugging Face, so here the LLM tests use a recorded fake | Yes, as in Corridor Router’s CI | No |
| LLM: Qwen2.5-7B on vLLM | No | No | Yes, and only after your yes, since a GPU costs money |
| Docker Compose stack, Helm in kind | Compose yes; kind runs in CI | Yes | No |
| Terraform for 3 clouds | Validated in CI only | `fmt` and `validate` | Nothing is applied |

So the README will show real numbers for the GNN, baselines, calibration, Monte Carlo, solver and the small LLM, and it will say plainly that the 7B model’s quality is untested until a GPU is switched on.

## Build order

Each step ends with green CI, so the project is showable at every step.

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
