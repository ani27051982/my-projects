<!-- Author: Animesh Kumar Dubey -->

# CrewOps Java services

Java 25 and Spring Boot 4.2 services of CrewOps. They share one PostgreSQL database (`crewops`, one
schema per owner), Kafka topics whose JSON Schemas live in [`../../contracts/events`](../../contracts/events),
Redis keys from [`../../contracts/redis-keys.md`](../../contracts/redis-keys.md) and the duty-rule set in
[`../../rules/part117.json`](../../rules/part117.json).

| Module | Port | What it does | Stores |
|---|---|---|---|
| `crewops-common` | – | Rule-set model, `LegalityGuard`, event records, audit hash chain, security helpers | – |
| `crew-ops-api` | 8081 | Console API: risks, scenarios, four-eyes approvals, rule-set and model promotions, audit, SSE | PostgreSQL `ops`, Redis |
| `roster-service` | 8082 | Owns the sandbox roster; applies a change only after the legality guard passes; outbox to Kafka | PostgreSQL `roster`, Redis |
| `notification-service` | 8083 | Messages each affected crew, retries with back-off, tracks acknowledgements | MongoDB `crew_messages` |
| `api-gateway` | 8080 | The one public entry point: Keycloak token check, Redis rate limits, circuit breakers, retries, correlation ids | Redis (rate-limit buckets) |

The guard runs the 14 shared fixtures in [`../../rules/fixtures`](../../rules/fixtures); the Python rule
checker runs the same files, so both languages must agree on every verdict.

## API gateway (`api-gateway`, port 8080)

Spring Cloud Gateway 5.1 (WebFlux, Spring Cloud 2026.0.1) in front of every public API. roster-service
(`/rosters/**`) is internal and has no route: only crew-ops-api calls it, with the service token.

| Path | Goes to (env variable, default) | Breaker / retry | Rate limit (replenish/s, burst) |
|---|---|---|---|
| `/api/v1/stream` (SSE) | crew-ops-api (`CREW_OPS_API_URI`, `http://crew-ops-api:8081`) | none; no response timeout | `RATE_STREAM_*` 1, 5 |
| `/api/v1/**` | crew-ops-api (`CREW_OPS_API_URI`) | `crew-ops-api`; GET retried | `RATE_API_*` 20, 40 |
| `/forecast/**` | delay-forecaster (`DELAY_FORECASTER_URI`, `http://delay-forecaster:8091`) | `delay-forecaster`; GET retried | `RATE_FORECAST_*` 10, 20 |
| `/risk/**` | risk-engine (`RISK_ENGINE_URI`, `http://risk-engine:8092`) | `risk-engine`; GET retried | `RATE_RISK_*` 10, 20 |
| `/notams/**` | notam-service (`NOTAM_SERVICE_URI`, `http://notam-service:8094`) | `notam-service`; GET retried | `RATE_NOTAMS_*` 10, 20 |
| `/briefings/**` | briefing-service (`BRIEFING_SERVICE_URI`, `http://briefing-service:8095`) | `briefing-service`; GET retried | `RATE_BRIEFINGS_*` 5, 10 |
| `/ws/**` (WebSocket) | notification-service (`NOTIFICATION_SERVICE_URI`, `http://notification-service:8083`) | none (long-lived) | `RATE_WS_*` 1, 5 |

Each rate is two variables, for example `RATE_API_REPLENISH` and `RATE_API_BURST`. Paths are passed on
unchanged.

- **Token check at the edge.** Every request needs a valid Keycloak JWT (signature, expiry, issuer), or the
  gateway answers 401 and the request never reaches a service. Only `/actuator/health/**` and
  `/actuator/prometheus` are open. `OIDC_ISSUER_URI` is the expected issuer; set `OIDC_JWK_SET_URI` when the
  gateway reaches Keycloak by another host name than the issuer's (inside Compose or Kubernetes). On `/ws/**`
  the token may come as `?access_token=` because browsers cannot set headers on a WebSocket. Roles are still
  checked by each service, which also validates the token again. `X-Service-Token` is stripped from every
  incoming request.
- **Rate limits.** `RequestRateLimiter` with Redis (`REDIS_HOST`, `REDIS_PORT`), one bucket per JWT subject
  (client IP when there is no token); over the limit the answer is 429. If Redis is down, requests are let
  through (Spring Cloud Gateway's default) rather than refused.
- **Circuit breakers, retries, timeouts.** Each routed service has its own Resilience4j breaker. A
  failure, a timeout or a 503/504 answer goes to `/fallback/{route}`, which answers
  `503 {"status":"DEGRADED","route":"risk-engine","reason":"UPSTREAM_ERROR|TIMEOUT|CIRCUIT_OPEN",...}` with
  `Retry-After: 10`. Only GET requests are retried (`RETRY_ATTEMPTS`, default 2, back-off 100 ms to 1 s).
  `GATEWAY_CONNECT_TIMEOUT_MS` (2000) and `GATEWAY_RESPONSE_TIMEOUT` (5s) bound each try; `BREAKER_TIMEOUT`
  (8s) bounds the whole call including retries. Breaker settings: `BREAKER_WINDOW` (20 calls),
  `BREAKER_MIN_CALLS` (10), `BREAKER_FAILURE_RATE` (50 %), `BREAKER_SLOW_CALL` (4s), `BREAKER_WAIT_OPEN` (10s).
- **Correlation ids and request log.** `X-Correlation-Id` is kept when the caller sends a short, plain one
  and created otherwise; it is sent to the service and returned on every answer, a 401 or a fallback
  included. One `crewops.gateway.access` log line per request: method, path, status, route, time, id.
- Behind a load balancer that sets `X-Forwarded-For`, set `FORWARD_HEADERS_STRATEGY=native` so the IP
  fallback key is the client's.

## Resilience patterns

| Where | Pattern | Settings (env, default) |
|---|---|---|
| crew-ops-api → roster-service | Retry ( CircuitBreaker ( TimeLimiter ( Bulkhead ( call ) ) ) ), instance `roster-service` | `ROSTER_BULKHEAD_MAX` 20, `ROSTER_BULKHEAD_WAIT` 100ms, `ROSTER_TIMEOUT` 4s, `ROSTER_RETRY_ATTEMPTS` 3, `BREAKER_*` |
| crew-ops-api → MLflow | CircuitBreaker `mlflow`; reads fall back to the last known model info | `MLFLOW_BREAKER_WAIT_OPEN` 30s |
| crew-ops-api → Kafka | Transactional outbox (`ops.outbox_event`) and `OpsOutboxRelay` | `OUTBOX_POLL_MS` 1000 |
| notification-service → channel | CircuitBreaker ( Bulkhead ( deliver ) ), instance `crew-channel` | `CHANNEL_BULKHEAD_MAX` 10, `CHANNEL_BULKHEAD_WAIT` 50ms, `CHANNEL_BREAKER_*` |
| api-gateway → every routed service | CircuitBreaker + fallback, GET retry, timeouts, rate limit | see above |

- **Retries only where a repeat is harmless.** `GET /rosters/version` is retried. `POST /rosters/apply` is
  retried only when it carries its idempotency key, the option id: roster-service returns the first result
  for a repeated option id, so a retry after a lost answer cannot change the roster twice. crew-ops-api does
  not call `POST /rosters/check` today; if it does, it can be retried the same way. 409 and 422 answers are
  normal results and never count as failures.
- **Open breaker or full bulkhead in crew-ops-api** answers 503 with `Retry-After: 10` (other upstream
  failures stay 502). A full bulkhead does not count against the breaker.
- **MLflow.** `GET /api/v1/models/{name}/champion` answers from MLflow (`"source": "LIVE"`) or, while MLflow
  fails or its breaker is open, from the last info this replica saw (`"source": "LAST_KNOWN"`, with
  `as_of`). The last known info is kept in memory per replica. Promotions never fall back: they fail and the
  approval rolls back.
- **notification-service.** A `DeliveryException` means one crew member could not be reached and does not
  count against the breaker; any other exception (the provider is down) does. While the breaker is open or
  the bulkhead is full the message stays `PENDING`, keeps its number of tries and comes round again after the
  base back-off (`crewops.notify.delivery{result="deferred"}`). Real failures keep the existing path: 6 tries
  with exponential back-off, then `UNDELIVERED`, the dead-letter state the duty officer sees. The relay sends
  one message at a time per replica today, so the bulkhead is the cap for when sends run in parallel.
- **Outbox in crew-ops-api: built.** crew-ops-api used to send `recovery.requested.v1` and
  `rules.changed.v1` to Kafka inside its database transaction. A send that succeeded followed by a failed
  commit would announce a rule set that roster-service and the solver adopt with no recorded four-eyes
  approval. Both events are now written to `ops.outbox_event` in the same transaction as the scenario or
  approval and published by `OpsOutboxRelay` (at-least-once, in id order, `FOR UPDATE SKIP LOCKED`), the same
  pattern as roster-service. A Kafka outage no longer fails an approval; the events wait in the table.
- **Saga: not built, on purpose.** Applying a recovery option is one local transaction in roster-service
  (version check, legality guard, assignment writes, version bump, outbox row), so there is no multi-service
  change to compensate. The steps after it, recording the decision in crew-ops-api and messaging crews, never
  require undoing a legal roster change: messages are retried and then escalated, and if crew-ops-api fails
  after roster-service committed, repeating the approval sends the same option id and roster-service returns
  the first result. A compensating "un-apply" would itself be a roster change that needs the guard, adding
  risk rather than removing it.

**Seeing breaker state.** Every service exports `resilience4j_circuitbreaker_state{name="..."}` (1 for the
current state), `resilience4j_circuitbreaker_calls_seconds_count{kind="failed|successful|not_permitted"}`,
`resilience4j_bulkhead_available_concurrent_calls` and `resilience4j_retry_calls_total` on
`/actuator/prometheus`. `/actuator/circuitbreakers` lists each breaker's state and failure rate; it is open
on crew-ops-api and notification-service (internal network only) and needs a token on the gateway. Breakers
are not part of the health checks, so an open breaker never restarts a pod.

```bash
curl -s localhost:8081/actuator/circuitbreakers | jq '.circuit_breakers'
curl -s localhost:8080/actuator/prometheus | grep 'resilience4j_circuitbreaker_state{.*state="open"'
```

## Build and test

```bash
cd services/java
JAVA_HOME=/path/to/jdk-25 mvn -B verify
```

`verify` runs unit tests (Surefire, `*Test`, jqwik `*Properties`), integration tests (Failsafe, `*IT`)
against PostgreSQL, MongoDB, Redis and Kafka in Testcontainers (Docker must be running), ArchUnit rules,
and fails a module whose JaCoCo line coverage is under 90 %. Reports: `*/target/site/jacoco/index.html`.

## Run locally

Defaults in each `application.yml` point at `localhost`: PostgreSQL `crewops`/`crewops` on 5432, MongoDB on
27017, Redis on 6379, Kafka on 9092, Keycloak realm `crewops` on 8180. Override with environment variables
such as `DB_URL`, `MONGO_URI`, `REDIS_HOST`, `KAFKA_BOOTSTRAP`, `OIDC_ISSUER_URI`, `ROSTER_SERVICE_URL`,
`SERVICE_TOKEN` and `MLFLOW_URL` (the gateway's variables are listed above).

```bash
mvn -pl roster-service -am spring-boot:run
```

## Container images

Build from this folder so the parent POM and `crewops-common` are in the context:

```bash
docker build -f roster-service/Dockerfile -t crewops/roster-service .
docker build -f api-gateway/Dockerfile -t crewops/api-gateway .
```

Images run as user 10001 on `eclipse-temurin:25-jre` with Spring Boot's layered jar. Health:
`/actuator/health/liveness`, `/actuator/health/readiness`; metrics: `/actuator/prometheus`; API docs:
`/swagger-ui.html`.
