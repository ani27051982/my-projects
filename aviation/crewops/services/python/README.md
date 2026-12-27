<!-- Author: Animesh Kumar Dubey -->

# CrewOps Python services

Python 3.13 package `crewops`: the seven FastAPI services, the ML pipeline and the tools, all behind one command.

```bash
python -m pip install -e '.[dev,mlops]' --extra-index-url https://download.pytorch.org/whl/cpu
crewops services                 # the services `crewops serve` can run, with ports
crewops serve risk               # one service (PORT overrides the default port)
crewops topics                   # the Kafka topics, where nothing else makes them (Amazon MSK)
crewops roster seed              # the simulated roster into roster-service's schema (once per database)
pytest -m "not real_llm" --cov=crewops
```

For a cloud, build the image with `--build-arg EXTRAS=mlops,otel,cloud`: the `cloud` extra holds the storage libraries for
`LAKE_URI=s3://...`, `abfs://...` or `gs://...` and the sign-in to Amazon MSK. Kafka's sign-in comes from
`KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_MECHANISM`, `KAFKA_SASL_USERNAME` and `KAFKA_SASL_PASSWORD`
([`kafka_security.py`](src/crewops/common/kafka_security.py)). `docker build --target airflow` gives the orchestrator's image.

The rules come from `rules/part117.json` at start. A rule set approved in crew-ops-api (`rules.changed.v1`) changes nothing
here: only roster-service follows it.

## Event flow

Every service reads its topics from Kafka when `KAFKA_BOOTSTRAP` is set (Compose and Kubernetes). Work is shared in
a consumer group named after the service (`CONSUMER_GROUP` overrides it; the Helm chart sets it to the group KEDA
watches). State that every replica needs is read from the start in a group of its own, without commits. Each consumer
runs on a supervised thread started with the app and is part of the readiness probe: a pod whose consumer has died is
taken out of service.

What happens to a message:

- **It is committed after its handler returns.** `publish` returns only when the broker has confirmed the result. If
  the broker does not (10 s), the input is not committed and is read again after a pause.
- **A message that fails** goes to `<topic>.dlq` with the error, and only then is it committed. In a replica's own
  group it is logged and counted (`crewops_events_total{outcome="unreadable"}`) instead, because every start reads it
  again.
- **What the broker refuses** (no right to a topic or group, no such topic) is logged once a minute and counted
  (`outcome="read_error"`); the client keeps trying and the pod stays ready.
- **A dependency that is down** (an open circuit, MongoDB away, a locked solve) is not a failure: the message is read
  again after a pause.
- **Debounced work** (risk runs, briefings) starts after the message is committed. A run whose result did not reach
  Kafka is tried again, and a normal stop finishes what is waiting. A killed pod loses it; the next event starts it
  again.

Without `KAFKA_BOOTSTRAP` nothing consumes and the HTTP endpoints answer, which is how the unit tests run.

## Who may call

Every endpoint except `/health/*` and `/metrics` needs an access token from Keycloak (`crewops.common.auth`). Reading
needs any ops role; every other call needs controller, scheduler or dispatcher. The reviewer of a NOTAM is the person
in the token.

| Setting | Default | Meaning |
|---|---|---|
| `OIDC_ISSUER_URI` | `http://localhost:8180/realms/crewops` | The `iss` every token must have |
| `OIDC_JWK_SET_URI` | from the issuer's discovery page | Where the signing keys are |
| `AUTH_ENABLED` | `true` | `false` turns the check off, for one service on your own machine without Keycloak |

A service that is overloaded refuses cheap reads first, with 429 and `Retry-After` (`crewops.common.http_guards`).

To try one service alone: `AUTH_ENABLED=false crewops serve risk`. Compose and Helm never set it.

| Service | Port | Consumes | Produces | HTTP (tests and manual runs) |
|---|---|---|---|---|
| ingest-service | 8090 | – | `flight.status.v1`, `wx.observation.v1`, `notam.raw.v1` | `POST /replay`, `POST /sources/poll` |
| graph-builder | 8096 | per replica `flight.status.v1`, `wx.observation.v1` | `network.snapshot.v1` (every `SNAPSHOT_EVERY`) | `POST /snapshots`, `GET /state` |
| delay-forecaster | 8091 | `network.snapshot.v1` | `delay.forecast.v1` (one per snapshot, its run id) | `POST /forecast`, `GET /model` |
| risk-engine | 8092 | `delay.forecast.v1`; per replica `flight.status.v1`, `roster.changed.v1` | `risk.items.v1`, Redis risk board, `risk:forecast:{runId}` | `POST /runs`, `GET /board/latest`, `GET /consumer` |
| recovery-solver | 8093 | `recovery.requested.v1`; per replica `roster.changed.v1` | `recovery.options.v1` | `POST /solve`, `GET /consumer` |
| notam-service | 8094 | `notam.raw.v1` | `notam.parsed.v1` or the review queue | `POST /notams/parse`, review endpoints |
| briefing-service | 8095 | `risk.items.v1`, `recovery.options.v1`, `notam.parsed.v1`; per replica these and `wx.observation.v1` | `briefing.ready.v1` | `POST /briefings`, `GET /briefings`, `GET /briefings/consumer` |

How the steps fit:

- **graph-builder** keeps leg and weather state from the feed and snapshots it on event time (the newest
  `occurred_at` seen), so a replayed day is snapshotted at its own simulated time. After a restart it reads the
  retained events again; it drops legs and weather older than two days.
- **delay-forecaster** scores the snapshot's feature rows (`<lake_path>/legs.parquet`, and `graph.pt` for the
  graph model). Without `MODEL_URI` the propagation baseline answers and the service is ready; a configured model
  that fails to load makes it not ready, as before. Every `MODEL_CHECK_S` (300) it looks at the registry alias and
  loads a new version. The forecast's `occurred_at` is the time it is made for, which later steps use as "now".
  `SHADOW_MODEL_URI` adds a second model to the answer of `POST /forecast` only.
- **risk-engine** debounces forecasts (`RISK_DEBOUNCE_S`=5 quiet, `RISK_MAX_WAIT_S`=30 at most), so a burst makes
  one Monte Carlo run on the newest forecast, for the day and the time of that forecast, with every departed leg of
  that day pinned to its actual delay. It stores the forecast it scored under `risk:forecast:{runId}` for the solver
  before it announces the risks.
- **crew-ops-api** (Java) opens a scenario per cluster at risk and asks for plans on `recovery.requested.v1`.
- **recovery-solver** keeps SolveWorker's rules: one solve per cluster (`lock:solve:{clusterId}`), a redelivered
  request (same `event_id`) is skipped while a new request for the same scenario is always solved, the solve fits in
  `deadline_s`. It plans against `risk:forecast:{runId}` (the run named in the request's risk ids). Without one it
  answers `TIMEOUT_NO_PLAN` with the reason `NO_FORECAST`; only without Kafka does it use the simulated storm day. It
  does not move a duty that has begun or a flight that has left. A request for a newer roster version than its copy
  holds waits up to 20 s for `roster.changed.v1`, then ends as `TIMEOUT_NO_PLAN` with the reason `ROSTER_BEHIND`.
- **briefing-service** collects the facts and writes one briefing per shift after a burst of new risk runs, plans
  or parsed NOTAMs (`BRIEFING_DEBOUNCE_S`=30, `BRIEFING_MAX_WAIT_S`=120). Shifts are `ops-<yyyymmdd>-AM|PM|NT`
  (06-14Z, 14-22Z, 22-06Z; `BRIEFING_SHIFT_PREFIX` changes `ops`) and follow the time of the data, not the clock.

## The simulated airline and roster-service

risk-engine and recovery-solver work on the simulated airline (`SIM_SEED`, default 7, three days from
2026-06-01). ingest-service replays the same schedule, so the leg ids match. `crewops roster seed` writes the same
airports, legs, crews, pairings and assignments, and each crew's last 28 days of duty, into PostgreSQL for roster-service (run it once after
roster-service has created its schema; `--reset` replaces a roster that is there; empty `roster.changed.v1` with it, see the [runbook](../../docs/runbook.md#upgrade-and-roll-back)). When a controller approves a
plan, roster-service publishes `roster.changed.v1`; risk-engine and recovery-solver apply it to their copy of the
world (`crewops.data.roster_sync`), so the next run and the next plan start from the roster as it is.

The end-to-end run with every service as a host process is `../../tests/e2e/run_local.sh`.
