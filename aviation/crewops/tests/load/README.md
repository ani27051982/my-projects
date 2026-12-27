<!-- Author: Animesh Kumar Dubey -->
# Load tests (k6)

`crewops.js` drives CrewOps through the api-gateway with Keycloak tokens, the way the console does, using
[k6](https://grafana.com/docs/k6/latest/) 2.4.0. Four flows run side by side:

| Flow | Calls | Threshold (p95) | Why that number |
| --- | --- | --- | --- |
| risk_board | `GET /api/v1/risks`, sometimes `GET /api/v1/scenarios` | 500 ms (p99 1.5 s) | The console reads the board many times a cycle; it is served from Redis |
| forecast | `POST /forecast` for a four-leg rotation | 2 s | One model call per request |
| notam | `POST /notams/parse` | 3 s | The LLM call, or the stand-in |
| recovery | open a recovery request (scheduler-1; an open one for that cluster is rejected first), wait for plans, approve the best one that changes something (dispatcher-1) | plans within 60 s; approve 2 s | The design's solve target: p95 under 60 s |

Across all flows fewer than 1% of requests may fail and 99% of checks must pass. A `409` on an approval (the
roster moved meanwhile) is expected and counted separately: CrewOps re-solves instead of writing blindly. A run
without clusters on the risk board, without a plan that changes something or without one applied approval fails.

## Run it

Start the Compose stack and play a day, so the risk board has clusters for the recovery flow:

```
cd deploy/compose
cp .env.example .env
# The gateway's per-user rate limits (20 requests a second) would refuse a load test; raise them for it.
printf 'RATE_API_REPLENISH=500\nRATE_API_BURST=1000\nRATE_FORECAST_REPLENISH=200\nRATE_FORECAST_BURST=400\nRATE_NOTAMS_REPLENISH=200\nRATE_NOTAMS_BURST=400\n' >> .env
docker compose up -d --build --wait
docker compose exec -T ingest-service crewops roster seed      # approvals need the simulated roster
docker compose --profile replay run --rm replay-day            # wait until the console shows crews at risk
```

Then, with k6 installed, or with its Docker image:

```
k6 run tests/load/crewops.js                                   # smoke: 1 minute, light (CI runs this)
k6 run -e PROFILE=normal tests/load/crewops.js                 # a normal shift: 5 minutes
k6 run -e PROFILE=peak tests/load/crewops.js                   # a storm day: ramps to 3x normal, 10 minutes
k6 run -e PROFILE=soak tests/load/crewops.js                   # normal load for an hour (memory, leaks, Redis TTLs)

docker run --rm --network host -v "$PWD/tests/load:/load" -w /load grafana/k6:2.4.0 \
  run -e PROFILE=normal -e SUMMARY_FILE=/load/summary-normal.json crewops.js
```

| Profile | Duration | Board / forecast / NOTAM requests per second | Recovery |
| --- | --- | --- | --- |
| smoke | 1 min | 5 / 2 / 2 | 1 user, 2 approvals |
| normal | 5 min | 20 / 5 / 5 | 2 users, 5 approvals each |
| peak | 10 min | ramps to 60 / 15 / 15 | 4 users, 8 approvals each |
| soak | 60 min | 20 / 5 / 5 | 2 users, 30 approvals each |

Settings: `GATEWAY_URL` (default http://localhost:8080), `KEYCLOAK_URL` (http://localhost:8180),
`CREWOPS_DEV_PASSWORD`, `PROFILE`, `SUMMARY_FILE` (default `summary.json`). The script signs in with the test
users' development password, so it cannot be pointed at production.

## Results

Each run ends with a short table on the console and writes the whole end-of-test summary as JSON
(`SUMMARY_FILE`), which CI keeps as an artifact. k6 2.4 deprecates its InfluxDB and Prometheus remote-write
outputs, so this project does not stream results there. While a test runs, watch Grafana
(http://localhost:3000): the gateway's request rate and latency, breakers, the solver's p95, and the warnings and
errors from Loki.

## Longer and bigger runs

- Run the load from a second machine, so k6 does not compete with the stack for CPU.
- For the peak and soak profiles give Docker at least 8 CPUs and 16 GB of memory, or run against a Kubernetes
  install (`deploy/helm`) with `GATEWAY_URL` pointing at its Gateway and a development Keycloak realm.
- Combine with a failure test: start `PROFILE=normal`, then cut a link with Toxiproxy (`tests/chaos/README.md`)
  and watch the error rate, the 503 DEGRADED answers (`gateway_degraded_503`) and the recovery afterwards.
- Compare runs by keeping the JSON summaries; the `recovery_time_to_options_ms` trend is the design's main
  number.
