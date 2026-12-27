<!-- Author: Animesh Kumar Dubey -->
# Failure tests (chaos)

These tests cut one dependency at a time on purpose and check that CrewOps degrades the way the design says,
then restore it and check that it recovers. They run on the whole Docker Compose stack with
[Toxiproxy](https://github.com/Shopify/toxiproxy) 2.13.0 between the services and their stores.

```
cd deploy/compose
cp .env.example .env
export COMPOSE_ENV_FILES=.env,chaos.env           # every docker compose call reads chaos.env after .env
docker compose up -d --build --wait
python3 ../../tests/chaos/run_chaos.py            # all five scenarios, about 10 minutes
CHAOS_ONLY=redis,llm python3 ../../tests/chaos/run_chaos.py
docker compose down -v
```

`chaos.env` (`COMPOSE_ENV_FILES` above, or `--env-file .env --env-file chaos.env` on every command) switches on the `chaos` profile and points every service at the proxy addresses (`DEP_*`,
`LLM_BASE_URL`), and shortens timeouts and breaker windows so that a cut shows within seconds.

| Link cut | What must happen while it is down | What must happen after the restore |
| --- | --- | --- |
| Redis | `GET /api/v1/risks` still answers 200 with `"stale": true`; the gateway stays ready (its rate limiter fails open) | The board is fresh again |
| PostgreSQL | The gateway answers `503` with `"status": "DEGRADED"` and a reason; its `crew-ops-api` breaker is `OPEN` in `/actuator/circuitbreakers` | Calls answer 200; the breaker is `CLOSED` |
| Kafka (Redpanda) | An approval is accepted (or, with no plan ready, a recovery request): the event waits in the outbox | The outbox delivers it to `roster.changed.v1` / `recovery.requested.v1` |
| LLM | Every NOTAM goes to the review queue (`status: REVIEW`), none is lost; notam-service shows `DEGRADED` on `/health/breakers` | NOTAMs are accepted again; `/health/breakers` is `UP` |
| MongoDB | notam-service stays alive; reads are answered with `503` within the gateway timeout | NOTAM reads answer 200 |

Kafka needs a special listener: Redpanda advertises `toxiproxy:29092` on its `CHAOS` listener, so after the
bootstrap every client connection still goes through the proxy. The LLM is `llm_standin_server.py`, an
OpenAI-compatible server that answers with the stand-in NOTAM rules, so the NOTAM service takes its real HTTP
path (timeouts, retries, breaker).

Without a replayed day there is no recovery plan to approve, so the Kafka scenario opens a recovery request
instead. `CHAOS_REPLAY=1` seeds roster-service with the simulated roster and replays a day first (CI does this),
and the Kafka scenario approves a real plan.

## Doing it by hand

Toxiproxy's API is on http://localhost:8474:

```
curl -s localhost:8474/proxies | python3 -m json.tool                     # every link and its state
curl -s -XPOST localhost:8474/proxies/redis -d '{"enabled": false}'       # cut Redis
curl -s -XPOST localhost:8474/proxies/llm/toxics \
  -d '{"name":"slow","type":"latency","stream":"downstream","attributes":{"latency":3000}}'   # a slow LLM
curl -s -XPOST localhost:8474/reset                                       # everything back
```

Watch the effect in Grafana (http://localhost:3000, the CrewOps dashboard: breakers, the risk board, warnings
and errors from Loki) and the alert mails in Mailpit (http://localhost:8025).

## In Kubernetes

The chart has Chaos Mesh experiments (PodChaos and NetworkChaos), off by default: `chaosMesh.enabled=true` in
`deploy/helm/crewops/values.yaml`. Chaos Mesh 2.8 supports Kubernetes 1.35 to 1.37 only, and the experiments
need Chaos Mesh installed in the cluster. Run them in a test cluster, never in production.

Each run writes `chaos-report.json` (every check with its result), which CI keeps as an artifact.
