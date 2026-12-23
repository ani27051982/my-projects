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
| Grafana (CrewOps overview) | http://localhost:3000 | `admin` / `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | |
| Jaeger | http://localhost:16686 | |
| MLflow | http://localhost:5000 | |
| MinIO console | http://localhost:9001 | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| Kafka (Redpanda) from the host | `localhost:19092` | |
| Airflow (`--profile airflow`) | http://localhost:8088 | printed in the orchestrator's log |

Without Keycloak or any backend, the console also runs on made-up data in the browser:
`cd frontend && npm ci && npm run dev` (it starts in demo mode).

Profiles: `replay` (the simulated day), `gpu` (vLLM with Qwen2.5-0.5B-Instruct; needs an NVIDIA GPU, the NVIDIA
Container Toolkit and a model download, then `LLM_BASE_URL=http://vllm:8000/v1` and
`LLM_MODEL=Qwen/Qwen2.5-0.5B-Instruct` in `.env`), `airflow` (the orchestrator).

## The console's calls

The console calls these paths on its own origin. In Kubernetes the Ingress sends them to the api-gateway; in
Docker Compose the console's nginx passes them to the gateway. The gateway checks every token.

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

## When something goes wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| Console says "The CrewOps gateway cannot be reached" | api-gateway down or its breaker for crew-ops-api is open | `docker compose ps api-gateway crew-ops-api`; the gateway's `/actuator/circuitbreakers` shows breaker states; the breaker closes by itself 10 s after the service recovers |
| Risk board shows **stale** | the last risk run missed its 3-minute budget, or no forecast arrived | Check `delay.forecast.v1` has new records and risk-engine's logs; the previous board stays in place, so nothing is lost |
| `RiskBoardStale` alert | as above, for more than one cycle | as above; check graph-builder is writing snapshots (`network.snapshot.v1`) |
| Approval answers "The roster moved" (409) | someone else changed the roster since the plans were made | Press **Ask for new plans**; the scenario returns to Solving and the solver plans against the current version |
| Approval refused by the legality guard (422) | the plan breaks a duty rule after a late change | The console lists the rule codes; reject the plans or ask for new ones |
| Dead letters growing (`DeadLettersGrowing`) | a consumer cannot process some events | `rpk topic consume <topic>.dlq -n 5` shows each failed event with its error; fix, then replay them onto the main topic |
| Redis down | cache only | Readers fall back to PostgreSQL and the cycle completes more slowly; restart Redis, nothing to restore |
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
