<!-- Author: Animesh Kumar Dubey -->

# CrewOps runbook

How to run CrewOps on one computer, how to check that it works, and what to do when a part of it misbehaves.
Cloud set-up is in [cloud-aws.md](cloud-aws.md), [cloud-azure.md](cloud-azure.md) and [cloud-gcp.md](cloud-gcp.md).

## Run it locally

```bash
cd deploy/compose
cp .env.example .env              # throwaway development passwords
docker compose up -d --build      # about 30 containers; the first build takes a while
docker compose --profile replay run --rm replay-day   # play one simulated storm day at ORD
```

| What | Where | Sign in |
|---|---|---|
| Console | http://localhost:5173 | `dispatcher-1`, `scheduler-1`, `viewer-1`, `controller-1`, `controller-2`, `crew-1` with `CREWOPS_DEV_PASSWORD` from `.env` (development only) |
| API (api-gateway) | http://localhost:8080 | Bearer token from Keycloak |
| Keycloak | http://localhost:8180 | `admin` / `KEYCLOAK_ADMIN_PASSWORD` |
| Grafana (CrewOps overview, with logs and alerts) | http://localhost:3000 | `admin` / `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | |
| Jaeger | http://localhost:16686 | |
| Loki (logs API; read them in Grafana) | http://localhost:3100 | |
| Alertmanager | http://localhost:9093 | |
| Mailpit (local mailbox with every alert mail) | http://localhost:8025 | |
| OpenTelemetry Collector (OTLP/HTTP in, health) | http://localhost:4318, http://localhost:13133 | |
| Toxiproxy API (`chaos` profile) | http://localhost:8474 | |
| MLflow | http://localhost:5000 | |
| MinIO console | http://localhost:9001 | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| Kafka (Redpanda) from the host | `localhost:19092` | |
| Airflow (`--profile airflow`) | http://localhost:8088 | printed in the orchestrator's log |

Without Keycloak or any backend, the console also runs on made-up data in the browser:
`cd frontend && npm ci && npm run dev` (it starts in demo mode).

Profiles: `replay` (the simulated day), `gpu` (vLLM with Qwen2.5-0.5B-Instruct; needs an NVIDIA GPU, the NVIDIA
Container Toolkit and a model download, then `LLM_BASE_URL=http://vllm:8000/v1` and
`LLM_MODEL=Qwen/Qwen2.5-0.5B-Instruct` in `.env`), `airflow` (the orchestrator), `chaos` (Toxiproxy between
the services and their stores, for the failure tests; start it with `COMPOSE_ENV_FILES=.env,chaos.env`).

## The console's calls

The console calls these paths on its own origin. In Kubernetes the Gateway API HTTPRoutes send them to the
api-gateway (an Ingress is only a fallback); in Docker Compose the console's nginx passes them to the gateway. The gateway checks every token.

| Console view | Call | Service behind the gateway |
|---|---|---|
| Network map, risk board | `GET /api/v1/risks` | crew-ops-api (reads `risk:latest` in Redis) |
| Ask for plans | `POST /api/v1/scenarios` | crew-ops-api |
| Recovery | `GET /api/v1/scenarios`, `GET /api/v1/scenarios/{id}` | crew-ops-api |
| Approve a plan | `POST /api/v1/scenarios/{id}/approve` with `Idempotency-Key` | crew-ops-api, then roster-service |
| Reject every plan | `POST /api/v1/scenarios/{id}/reject` with a reason | crew-ops-api |
| Ask for new plans after a 409 | `POST /api/v1/scenarios/{id}/resolve` | crew-ops-api |
| NOTAM review | `GET /notams/review`, `POST /notams/{id}/confirm`, `POST /notams/{id}/correct` | notam-service |
| Briefings | `GET /briefings?shift_id=`, `POST /briefings` | briefing-service |
| Live updates | WebSocket `/ws/notifications?access_token=`; after two failed opens, server-sent events from `GET /api/v1/stream` | notification-service; crew-ops-api |

## Check that it works

- `python3 tests/e2e/replay_day.py` (from the project folder, with the stack up) replays a day and checks flight
  status, delay forecasts and risk items on Kafka, the risk board and a scenario with plans behind the gateway,
  an approval and its idempotent repeat, the roster change on `roster.changed.v1`, and a briefing.
- Grafana's **CrewOps overview** dashboard: crews above the threshold, board staleness, solver p95, breakers,
  forecast outcomes (model, baseline fallback, shadow) and dead letters.
- `docker compose exec redpanda rpk topic list` shows the 12 topics from `contracts/events` and their `.dlq` twins.
- `python3 tests/e2e/observability_check.py` checks the logs and alerts path: a log line over OTLP reaches Loki
  (also found by `trace_id`), container logs arrive from Docker's files, a test alert reaches Mailpit and the
  webhook, and a log line fires the `ModelGateFailed` log alert.

## When something goes wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| Console says "The CrewOps gateway cannot be reached" | api-gateway down or its breaker for crew-ops-api is open | `docker compose ps api-gateway crew-ops-api`; the gateway's `/actuator/circuitbreakers` shows breaker states; the breaker closes by itself 10 s after the service recovers |
| Risk board shows **stale** | the last risk run missed its 3-minute budget, or no forecast arrived | Check `delay.forecast.v1` has new records and risk-engine's logs; the previous board stays in place, so nothing is lost |
| `RiskBoardStale` alert | as above, for more than one cycle | as above; check graph-builder is writing snapshots (`network.snapshot.v1`) |
| Approval answers "The roster moved" (409) | someone else changed the roster since the plans were made | Press **Ask for new plans**; the scenario returns to Solving and the solver plans against the current version |
| Approval refused by the legality guard (422) | the plan breaks a duty rule after a late change | The console lists the rule codes; reject the plans or ask for new ones |
| Dead letters growing (`DeadLettersGrowing`) | a consumer cannot process some events | `rpk topic consume <topic>.dlq -n 5` shows each failed event with its error; fix, then replay them onto the main topic |
| Redis down | cache only | The risk board answers with `"stale": true` (an empty board) instead of failing; the gateway's rate limiter lets calls through; restart Redis, nothing to restore. The failure test checks this |
| Gateway answers 503 `"status": "DEGRADED"` | a service behind it times out or fails; `reason` says `TIMEOUT`, `CIRCUIT_OPEN` or `UPSTREAM_ERROR` | See [Circuit breaker open](#circuit-breaker-open) |
| NOTAMs pile up in review | the LLM is unsure (confidence under 0.8) or timed out | Confirm or correct them in the console; with the stand-in LLM many NOTAMs land here by design |
| Briefing marked **Template** | the model's drafts failed the grounding check twice | Expected sometimes; the template uses only checked facts |
| `ForecastCoverageOutOfBand` | p10 to p90 coverage left 70 to 90% for a day | Roll back: point the `champion` alias in MLflow to the previous version; the forecaster reloads it |
| A service will not start | a dependency is not healthy yet | `docker compose ps` and `docker compose logs <service>`; init jobs (`kafka-topics`, `network-migrate`, `lake-init`) must have exited 0 |

## Operations

- **Switch the GPU on (costs money in the cloud):** scale the GPU pool to one node in Terraform, then
  `--set vllm.enabled=true` (the chart points the NOTAM and briefing services at vLLM) or
  `--set services.delay-forecaster.gpu.enabled=true`.
- **Rotate a secret:** change it in the cloud's secret manager; External Secrets refreshes the runtime Secret
  within an hour (`refreshInterval`); restart the deployments to pick it up at once.
- **Promote a model:** only through the console's model approval (crew-ops-api audits it), which moves the MLflow
  alias; never by changing an image tag.
- **Scale:** HPA handles CPU; with KEDA on, risk-engine and recovery-solver follow Kafka lag
  (one solve per solver pod).
- **Reset the local stack:** `docker compose down -v` removes every volume; Keycloak re-imports its realm on start.
- **Service-to-service sign-in:** in Kubernetes crew-ops-api calls roster-service with a Keycloak client-credentials
  token (client `crew-ops-api`); with `workloadIdentity.enabled=true` it proves who it is with its projected
  service account token, so no client secret exists anywhere. Without it, put the client secret into the runtime
  Secret as `roster-client-secret`. Docker Compose keeps the shared `X-Service-Token`.
- **The way in:** the chart's Gateway and HTTPRoutes (`kubectl get gateway,httproute -n crewops`); a route's
  `status.parents[].conditions` says whether the controller accepted it. `ingress.enabled=true` (with
  `gatewayApi.enabled=false`) is the fallback for clusters without Gateway API.

## Logs

Every service writes JSON lines to stdout and sends the same lines over OTLP to the OpenTelemetry Collector, with
the trace id of the request. The collector drops personal fields (names, e-mail addresses, crew contact details,
tokens) and writes the logs to Loki through its OTLP endpoint (`/otlp`). Containers that cannot send OTLP (the data
stores, Keycloak, nginx, the one-shot jobs) carry the label `crewops.logs=file`; the collector reads their lines
from Docker's log files instead, so nothing is stored twice. Loki keeps 7 days.

- **Grafana → CrewOps overview → Logs and alerts**: log lines per service and level, the firing alerts, and the
  warnings and errors with a link from each `trace_id` to its trace in Jaeger.
- **Grafana → Explore → Loki**, for example:
  - `{service_name="crew-ops-api"} | detected_level="error"`: errors from one service
  - `{service_name=~".+"} | trace_id="<id>"`: every line of one request, across services
  - `{service_name="notam-service"} |= "review"`: NOTAMs sent to people
- **From a trace**: in Jaeger (inside Grafana) a span's **Logs for this span** opens its lines in Loki.
- **Without Grafana**: `docker compose logs -f <service>` still works.
- **Kubernetes**: the cloud's log service collects stdout (CloudWatch Logs, Azure Monitor Logs, Cloud Logging,
  see the cloud pages); or switch on the chart's collector, Loki and Alertmanager (`observability.*`).

## Alerts

Prometheus evaluates the metric rules (`deploy/compose/prometheus/alerts.yml`), Loki's ruler the log rules
(`deploy/compose/loki/rules/`), and both send to Alertmanager. `page` alerts go out at once, by mail and to the
webhook; `warn` alerts wait 5 minutes to be grouped and go by mail; both repeat every 4 hours while firing. In
Docker Compose the mail lands in Mailpit (http://localhost:8025) and the webhook is a placeholder that only logs
(`docker compose logs alert-webhook`); for real delivery, put your mail server and a Slack, Teams, PagerDuty or
Opsgenie webhook into `alertmanager/alertmanager.yml` (in Kubernetes: `observability.alertmanager` in the values,
with the SMTP password in the runtime Secret). Silence an alert during planned work in Alertmanager's page.

| Alert | Severity | Source |
| --- | --- | --- |
| `ServiceDown` | page | metrics |
| `HighServerErrorRate` (more than 5% 5xx) | page | metrics |
| `CircuitBreakerOpen` | warn | metrics |
| `KafkaConsumerLagHigh` (more than 1,000 behind for 10 minutes) | warn | metrics |
| `RiskBoardStale` | warn | metrics |
| `LlmReviewRateHigh` (more than 30% of NOTAMs to review) | warn | metrics |
| `SolverSlow`, `DeadLettersGrowing`, `ForecastCoverageOutOfBand` | warn | metrics |
| `ModelGateFailed` | warn | logs (ml-pipeline) |
| `ErrorLogBurst` (more than 50 error lines in 5 minutes) | warn | logs |
| `LogsNotReachingLoki` | warn | the collector's own metrics |

### Circuit breaker open

The gateway answers `503` with `"status": "DEGRADED"` for that route, and the console says so. Check the service
behind it (`docker compose ps`, its logs in Loki), then the gateway's `/actuator/circuitbreakers` (Java services)
or the Python service's `/health/breakers`. Breakers try again by themselves (10 s in the gateway, 30 s in the
Python services); nothing needs resetting once the cause is fixed.

### High 5xx

Find the route and the cause in Grafana (gateway requests by route and status), then the error lines:
`{service_name="api-gateway"} | detected_level="error"` and the same for the service behind it.

### Kafka lag

A consumer group is falling behind: look at its service's logs and CPU. risk-engine and recovery-solver scale
on lag when KEDA is on. Messages are kept for 7 days, so lag loses nothing; dead letters are separate.

### Risk board stale

See the table above. If Redis is down, the board is marked stale until it is back; the risk runs still publish
`risk.items.v1`.

### LLM review rate high

The LLM is down, slow (over `LLM_TIMEOUT_S`) or unsure. NOTAMs are never dropped: they wait in the review queue.
Check the LLM server (vLLM's health, GPU node), notam-service's `/health/breakers`, and its logs. With the
stand-in LLM a high review rate is expected.

### Model gate failed

The nightly training's candidate did not beat both baselines, so the champion stayed. Read the run in MLflow
(the gate's reasons are logged); no action is needed unless it repeats.

## Failure tests (chaos)

`tests/chaos/run_chaos.py` cuts PostgreSQL, Kafka, Redis, MongoDB and the LLM one at a time through Toxiproxy,
checks the degraded behaviour (503 DEGRADED and an open breaker, approvals accepted through the outbox, NOTAMs to
review, a stale risk board), restores each link and checks recovery. How to run it, and how to cut links by hand:
[tests/chaos/README.md](../tests/chaos/README.md). CI's `chaos` job runs it on every change. In a test cluster
the chart's Chaos Mesh experiments do the same (`chaosMesh.enabled`; Chaos Mesh 2.8 needs Kubernetes 1.35 to 1.37).

## Load tests

`tests/load/crewops.js` (k6 2.4.0) reads the risk board, asks for forecasts, parses NOTAMs and runs the
recovery request and approval flow through the gateway, with thresholds from the design (plans within 60 s at
p95, board reads under 500 ms at p95, under 1% errors). CI's `load` job runs the one-minute smoke profile;
`normal`, `peak` and `soak` are for longer runs: [tests/load/README.md](../tests/load/README.md).

## Security scans

CI builds every image, lists its contents with Syft (SPDX and CycloneDX SBOMs, kept as artifacts) and scans
them with Grype, failing on a high or critical vulnerability that has a fix. The source tree's Maven, pip and npm
dependencies get the same scan, the console gets `npm audit --audit-level=high`, and gitleaks looks for secrets in
the CrewOps tree and its history. To accept a finding for a while, add it to
`deploy/security/scan-exceptions.yaml` with a reason, an owner and an end date (at most 90 days); CI fails once
the date has passed.
