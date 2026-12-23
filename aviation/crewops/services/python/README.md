<!-- Author: Animesh Kumar Dubey -->

# CrewOps Python services

Python 3.13 package `crewops`: the seven FastAPI services, the ML pipeline and the tools, all behind one command.

```bash
python -m pip install -e '.[dev,mlops]' --extra-index-url https://download.pytorch.org/whl/cpu
crewops services                 # the services `crewops serve` can run, with ports
crewops serve risk               # one service (PORT overrides the default port)
crewops roster seed              # the simulated roster into roster-service's schema (once per database)
pytest -m "not real_llm" --cov=crewops
```

## Event flow

Every service reads its topics from Kafka when `KAFKA_BOOTSTRAP` is set (Compose and Kubernetes), in a consumer
group named after the service (`CONSUMER_GROUP` overrides it; the Helm chart sets it to the group KEDA watches).
Each consumer runs on a supervised thread started with the app, commits after its handler returns, sends a message
that fails to `<topic>.dlq` with the error, and is part of the readiness probe: a pod whose consumer has died is
taken out of service. A dependency that is down (an open circuit, MongoDB away, a locked solve) is not
dead-lettered: the message is read again after a pause. Without `KAFKA_BOOTSTRAP` nothing consumes and the HTTP
endpoints answer, which is how the unit tests run.

| Service | Port | Consumes | Produces | HTTP (tests and manual runs) |
|---|---|---|---|---|
| ingest-service | 8090 | – | `flight.status.v1`, `wx.observation.v1`, `notam.raw.v1` | `POST /replay`, `POST /sources/poll` |
| graph-builder | 8096 | `flight.status.v1`, `wx.observation.v1` | `network.snapshot.v1` (every `SNAPSHOT_EVERY`) | `POST /snapshots`, `GET /state` |
| delay-forecaster | 8091 | `network.snapshot.v1` | `delay.forecast.v1` (one per snapshot, its run id) | `POST /forecast`, `GET /model` |
| risk-engine | 8092 | `delay.forecast.v1`; per replica `flight.status.v1`, `roster.changed.v1` | `risk.items.v1`, Redis risk board, `risk:forecast:{runId}` | `POST /runs`, `GET /board/latest`, `GET /consumer` |
| recovery-solver | 8093 | `recovery.requested.v1`; per replica `roster.changed.v1` | `recovery.options.v1` | `POST /solve`, `GET /consumer` |
| notam-service | 8094 | `notam.raw.v1` | `notam.parsed.v1` or the review queue | `POST /notams/parse`, review endpoints |
| briefing-service | 8095 | `risk.items.v1`, `recovery.options.v1`, `notam.parsed.v1`, `wx.observation.v1` | `briefing.ready.v1` | `POST /briefings`, `GET /briefings`, `GET /briefings/consumer` |

How the steps fit:

- **graph-builder** keeps leg and weather state from the feed and snapshots it on event time (the newest
  `occurred_at` seen), so a replayed day is snapshotted at its own simulated time.
- **delay-forecaster** scores the snapshot's feature rows (`<lake_path>/legs.parquet`, and `graph.pt` for the
  graph model). Without `MODEL_URI` the propagation baseline answers and the service is ready; a configured model
  that fails to load makes it not ready, as before.
- **risk-engine** debounces forecasts (`RISK_DEBOUNCE_S`=5 quiet, `RISK_MAX_WAIT_S`=30 at most), so a burst makes
  one Monte Carlo run on the newest forecast, with every departed leg pinned to its actual delay. It stores the
  forecast it scored under `risk:forecast:{runId}` for the solver.
- **crew-ops-api** (Java) opens a scenario per cluster at risk and asks for plans on `recovery.requested.v1`.
- **recovery-solver** keeps SolveWorker's rules: one solve per cluster (`lock:solve:{clusterId}`), a request already
  answered for the same scenario and roster version is skipped, the solve fits in `deadline_s`. It plans against
  `risk:forecast:{runId}` (the run named in the request's risk ids); without one, the simulated storm day.
- **briefing-service** collects the facts and writes one briefing per shift after a burst of new risk runs, plans
  or parsed NOTAMs (`BRIEFING_DEBOUNCE_S`=30, `BRIEFING_MAX_WAIT_S`=120). Shifts are `ops-<yyyymmdd>-AM|PM|NT`
  (06-14Z, 14-22Z, 22-06Z; `BRIEFING_SHIFT_PREFIX` changes `ops`).

## The simulated airline and roster-service

risk-engine and recovery-solver work on the simulated airline (`SIM_SEED`, default 7, three days from
2026-06-01). ingest-service replays the same schedule, so the leg ids match. `crewops roster seed` writes the same
airports, legs, crews, pairings and assignments into PostgreSQL for roster-service (run it once after
roster-service has created its schema; `--reset` replaces a roster that is there). When a controller approves a
plan, roster-service publishes `roster.changed.v1`; risk-engine and recovery-solver apply it to their copy of the
world (`crewops.data.roster_sync`), so the next run and the next plan start from the roster as it is.

The end-to-end run with every service as a host process is `../../tests/e2e/run_local.sh`.
