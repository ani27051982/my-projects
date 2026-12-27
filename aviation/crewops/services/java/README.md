<!-- Author: Animesh Kumar Dubey -->

# CrewOps Java services

Java 25 and Spring Boot 4.2 services of CrewOps. They share one PostgreSQL database (`crewops`, one
schema per owner), Kafka topics whose JSON Schemas live in [`../../contracts/events`](../../contracts/events),
Redis keys from [`../../contracts/redis-keys.md`](../../contracts/redis-keys.md) and the duty-rule set in
[`../../rules/part117.json`](../../rules/part117.json).

| Module | Port | What it does | Stores |
|---|---|---|---|
| `crewops-common` | – | Rule-set model, `LegalityGuard`, event records, audit hash chain, security helpers | – |
| `crew-ops-api` | 8081 | Console API: risks, scenarios, approve or reject plans, four-eyes approvals, rule-set and model promotions, audit, SSE, prioritised load shedding | PostgreSQL `ops`, Redis |
| `roster-service` | 8082 | Owns the sandbox roster; applies a change only after the legality guard passes; outbox to Kafka | PostgreSQL `roster`, Redis |
| `notification-service` | 8083 | Messages each affected crew, retries with back-off, tracks acknowledgements; the console's live WebSocket feed | MongoDB `crew_messages` |
| `api-gateway` | 8080 | The one public entry point: Keycloak token check, Redis rate limits, circuit breakers, retries, correlation ids | Redis (rate-limit buckets) |

The guard runs the 15 shared fixtures in [`../../rules/fixtures`](../../rules/fixtures); the Python rule
checker runs the same files, so both languages must agree on every verdict. In the 168 h and 672 h windows the
part of a duty that lies inside the window counts, not the whole duty or nothing. A change is also checked against
the duties after it: a duty added today counts in the totals of the whole week, and of four weeks, that follow.

## Events

The whole chain runs on Kafka; no step waits for an HTTP call. The Java side:

| Service | Consumes (group) | Produces |
|---|---|---|
| crew-ops-api | `risk.items.v1` (opens one scenario per cluster at risk), `recovery.options.v1` (stores the plans), `briefing.ready.v1` (audit and SSE), group `crew-ops-api` | `recovery.requested.v1`, `rules.changed.v1` through `ops.outbox_event` |
| roster-service | `rules.changed.v1`, group `roster-service` | `roster.changed.v1` through `roster.outbox_event` |
| notification-service | `roster.changed.v1` (group `notification-service`); `briefing.ready.v1` from the start in a group per replica, so every replica can name the latest briefing; the live feed reads `roster.changed.v1`, `risk.items.v1`, `recovery.options.v1`, `briefing.ready.v1` in a group per replica | crew messages (MongoDB) |

The Python services consume their own topics in groups named after them: graph-builder (`flight.status.v1`,
`wx.observation.v1`), delay-forecaster (`network.snapshot.v1`), risk-engine (`delay.forecast.v1`, plus
`flight.status.v1` and `roster.changed.v1` per replica), recovery-solver (`recovery.requested.v1`, plus
`roster.changed.v1` per replica), notam-service (`notam.raw.v1`) and briefing-service (risk, plan, NOTAM and
weather events). So a replayed day goes from flight status to snapshots, forecasts, risk items, a scenario that
crew-ops-api opens, plans from the solver and, after a controller's approval, a roster change, by itself.

roster-service holds the simulated airline's roster once `crewops roster seed` (Python) has written it; the risk
engine and the solver plan with the same crews and pairings and follow approved changes on `roster.changed.v1`.
A multi-day pairing becomes one duty period per stretch of legs between rest breaks (a gap of at least
`ROSTER_DUTY_BREAK`, default 8h, between two legs); each duty keeps the pairing id, so the guard checks every
duty of the pairing and the rest between them.

**When an event cannot be handled** (`ConsumerErrors` in `crewops-common`, the same in all three services): while
PostgreSQL, MongoDB or roster-service is away the event is tried again, after a second at first and later every ten,
for as long as it takes; the partition waits and nothing is skipped. An event that cannot be read goes to
`<topic>.dlq` at once, any other failure after three more tries. A dead letter is
`{"error", "topic", "value"}`, as from the Python services, and is counted in
`crewops_events_total{outcome="dlq"}`, which starts at 0 for every topic a service listens to, so the alert sees the
first one too.

**An answer without a plan.** `NO_LEGAL_PLAN` closes the scenario as "No legal plan". `TIMEOUT_NO_PLAN` (no time, no
forecast, or a roster copy that is behind) says nothing about the rules: the scenario becomes `EXPIRED`, the audit entry
keeps the solver's `binding_rules`, and the next risk run may open the cluster again.

**Order.** `roster.changed.v1` has one key for all changes, so they share a partition, and only one replica at a
time sends from an outbox table (advisory lock). Consumers get roster changes in version order.

**Rule sets.** `rules.changed.v1` is followed by roster-service: it reads the active version from
`roster.duty_rule_set` for every check, so all its replicas switch at once. Two limits, stated plainly: there is no
upload for rule sets, a new one has to be inserted into that table with SQL (`rule_set_id`, `version`, `body` as in
`rules/part117.json`), and the solver does not follow the event, it plans with `rules/part117.json`. After a switch
the guard is therefore the only check with the new rules, and it refuses plans that break them (422).

## API gateway (`api-gateway`, port 8080)

Spring Cloud Gateway 5.1 (WebFlux, Spring Cloud 2026.0.1) in front of every public API. roster-service
(`/rosters/**`) is internal and has no route: only crew-ops-api calls it, with its service-account token.

| Path | Goes to (env variable, default) | Breaker / retry | Rate limit (replenish/s, burst) |
|---|---|---|---|
| `/api/v1/stream` (SSE) | crew-ops-api (`CREW_OPS_API_URI`, `http://crew-ops-api:8081`) | none; no response timeout | `RATE_STREAM_*` 1, 5 |
| POST approve, reject and resolve of a scenario, approve of a change request | crew-ops-api (`CREW_OPS_API_URI`) | `crew-ops-api-decisions`; never retried | `RATE_API_*` 20, 40 |
| `/api/v1/**`, everything else | crew-ops-api (`CREW_OPS_API_URI`) | `crew-ops-api`; GET retried | `RATE_API_*` 20, 40 |
| `/forecast/**` | delay-forecaster (`DELAY_FORECASTER_URI`, `http://delay-forecaster:8091`) | `delay-forecaster`; GET retried | `RATE_FORECAST_*` 10, 20 |
| `/risk/board/latest`, `/risk/runs/**` (sent on without `/risk`) | risk-engine (`RISK_ENGINE_URI`, `http://risk-engine:8092`) | `risk-engine`; GET retried | `RATE_RISK_*` 10, 20 |
| `POST /notams/parse` | notam-service (`NOTAM_SERVICE_URI`) | `notam-service-parse`; never retried | `RATE_NOTAMS_*` 10, 20 |
| `/notams/**`, everything else | notam-service (`NOTAM_SERVICE_URI`, `http://notam-service:8094`) | `notam-service`; GET retried | `RATE_NOTAMS_*` 10, 20 |
| `/briefings/**` | briefing-service (`BRIEFING_SERVICE_URI`, `http://briefing-service:8095`) | `briefing-service`; GET retried | `RATE_BRIEFINGS_*` 5, 10 |
| `/messages`, `/acks/**` | notification-service (`NOTIFICATION_SERVICE_URI`, `http://notification-service:8083`) | `notification-service`; GET retried | `RATE_MESSAGES_*` 5, 10 |
| `/ws/**` (WebSocket) | notification-service (`NOTIFICATION_SERVICE_URI`, `http://notification-service:8083`) | none (long-lived) | `RATE_WS_*` 1, 5 |

Each rate is two variables, for example `RATE_API_REPLENISH` and `RATE_API_BURST`. Apart from `/risk`, paths are
passed on unchanged. An encoded slash (`%2F`) in a path is refused with 400, so a NOTAM review sends its id
(`A0412/26`) in the body: `POST /notams/review/confirm` and `/notams/review/correct`.

- **Token check at the edge.** Every request needs a valid Keycloak JWT (signature, expiry, issuer), or the
  gateway answers 401 and the request never reaches a service. Only `/actuator/health/**` and
  `/actuator/prometheus` are open. `OIDC_ISSUER_URI` is the expected issuer; set `OIDC_JWK_SET_URI` when the
  gateway reaches Keycloak by another host name than the issuer's (inside Compose or Kubernetes). On `/ws/**`
  the token may come as `?access_token=` because browsers cannot set headers on a WebSocket. Roles are still
  checked by each service, which also validates the token again. `X-Service-Token` is stripped from every
  incoming request. The query, and with it that token, is left out of the access log and of the traces.
- **Rate limits.** `RequestRateLimiter` with Redis (`REDIS_HOST`, `REDIS_PORT`), one bucket per JWT subject.
  A request without a valid token never gets that far: it is a 401 first, and those are not limited. Over the limit the answer is 429 with `Retry-After`. Every limited answer
  carries the IETF headers (draft 12) `RateLimit-Policy: "crew-ops-api";q=40;w=2` (quota = burst, window =
  seconds to refill it) and `RateLimit: "crew-ops-api";r=37;t=1` (tokens left, seconds until full); the older
  `X-RateLimit-*` headers are still sent.
- **Redis down: fail-open, with a metric.** Requests are let through, without RateLimit headers, and
  `crewops_gateway_ratelimit_failopen_total{route}` counts them so an alert can fire. Failing closed would turn
  a cache outage into a full console outage, while every service still checks the token and its roles and
  crew-ops-api sheds its own load; a short window without per-user limits is the smaller risk. Redis calls
  time out after `REDIS_TIMEOUT` (500ms), so a dead Redis adds at most that to a request.
- **Circuit breakers, retries, timeouts.** Each routed service has its own Resilience4j breaker. Decisions in
  crew-ops-api have one apart from its reads, so failing reads never lock a controller out, and so has the reading
  of a NOTAM, which waits for the language model. A
  failure, a timeout or a 503/504 answer goes to `/fallback/{route}`, which answers
  `503 {"status":"DEGRADED","route":"risk-engine","reason":"UPSTREAM_ERROR|TIMEOUT|CIRCUIT_OPEN",...}` with
  `Retry-After: 10`. Only GET requests are retried (`RETRY_ATTEMPTS`, default 2, back-off 100 ms to 1 s).
  `GATEWAY_CONNECT_TIMEOUT_MS` (2000) and `GATEWAY_RESPONSE_TIMEOUT` (5s) bound each try; `BREAKER_TIMEOUT`
  (8s) bounds the whole call including retries. Three routes may take longer, because their services do: decisions
  (`DECISION_RESPONSE_TIMEOUT_MS` 15000, `BREAKER_TIMEOUT_DECISIONS` 16s), briefings
  (`BRIEFINGS_RESPONSE_TIMEOUT_MS` 55000, `BREAKER_TIMEOUT_BRIEFINGS` 56s) and `POST /notams/parse`
  (`NOTAM_PARSE_RESPONSE_TIMEOUT_MS` 55000, `BREAKER_TIMEOUT_NOTAM_PARSE` 56s). Breaker settings: `BREAKER_WINDOW` (20 calls),
  `BREAKER_MIN_CALLS` (10), `BREAKER_FAILURE_RATE` (50 %), `BREAKER_SLOW_CALL` (4s), `BREAKER_WAIT_OPEN` (10s).
- **Correlation ids and request log.** `X-Correlation-Id` is kept when the caller sends a short, plain one
  and created otherwise; it is sent to the service and returned on every answer, a 401 or a fallback
  included. One `crewops.gateway.access` log line per request with `correlation_id`, `http_method`,
  `url_path`, `http_status`, `route` and `duration_ms` as JSON fields. The Java services keep the id, log it
  on every line of the request and pass it on (crew-ops-api to roster-service).
- **Idempotency-Key** (draft 09) passes through unchanged; only GET is ever retried, so a POST with a key is
  sent once.
- Behind a load balancer that sets `X-Forwarded-For`, set `FORWARD_HEADERS_STRATEGY=native` so the services see
  the client's address.

## Resilience patterns

| Where | Pattern | Settings (env, default) |
|---|---|---|
| crew-ops-api → roster-service | Retry ( CircuitBreaker ( TimeLimiter ( Bulkhead ( call ) ) ) ), instance `roster-service` | `ROSTER_BULKHEAD_MAX` 20, `ROSTER_BULKHEAD_WAIT` 100ms, `ROSTER_TIMEOUT` 4s, `ROSTER_RETRY_ATTEMPTS` 3, `BREAKER_*` |
| crew-ops-api → MLflow | CircuitBreaker `mlflow`; reads fall back to the last known model info, promotions wait in the outbox | `MLFLOW_BREAKER_WAIT_OPEN` 30s |
| crew-ops-api → Kafka | Transactional outbox (`ops.outbox_event`) and `OpsOutboxRelay` | `OUTBOX_POLL_MS` 1000 |
| notification-service → channel | CircuitBreaker ( Bulkhead ( deliver ) ), instance `crew-channel` | `CHANNEL_BULKHEAD_MAX` 10, `CHANNEL_BULKHEAD_WAIT` 50ms, `CHANNEL_BREAKER_*` |
| api-gateway → every routed service | CircuitBreaker + fallback, GET retry, timeouts, rate limit | see above |
| crew-ops-api, incoming | Prioritised load shedding (reads first, decisions never) | `LOADSHED_*`, see below |
| crew-ops-api, roster-service → PostgreSQL | Fail fast: 503 + `Retry-After: 5` after the pool's connection timeout, readiness DOWN | `DB_CONNECT_TIMEOUT_MS` 2000, `DB_SOCKET_TIMEOUT_S` 30 |
| crew-ops-api → Redis | Idempotency fast path only; approvals carry on when Redis is down (database guard) | `REDIS_TIMEOUT` 500ms |

- **Retries only where a repeat is harmless.** `GET /rosters/version` is retried. `POST /rosters/apply` is
  retried only when it carries its idempotency key, the option id: roster-service returns the first result
  for a repeated option id, so a retry after a lost answer cannot change the roster twice. crew-ops-api does
  not call `POST /rosters/check` today; if it does, it can be retried the same way. 400, 409 and 422 answers are
  normal results and never count as failures.
- **Open breaker or full bulkhead in crew-ops-api** answers 503 with `Retry-After: 10` (other upstream
  failures stay 502). A full bulkhead does not count against the breaker.
- **MLflow.** `GET /api/v1/models/{name}/champion` answers from MLflow (`"source": "LIVE"`) or, while MLflow
  fails or its breaker is open, from the last info this replica saw (`"source": "LAST_KNOWN"`, with
  `as_of`). The last known info is kept in memory per replica. An approved promotion is committed first and then
  carried out by `ModelPromotionRelay` from the outbox, so the champion alias never moves without a recorded
  approval. While MLflow is away the promotion waits; when MLflow refuses the version, the change request becomes
  `FAILED`. The audit chain gets `MODEL_PROMOTED` or `MODEL_PROMOTION_FAILED`.
- **notification-service.** A `DeliveryException` means one crew member could not be reached and does not
  count against the breaker; any other exception (the provider is down) does. While the breaker is open or
  the bulkhead is full the message stays `PENDING`, keeps its number of tries and comes round again after the
  base back-off (`crewops.notify.delivery{result="deferred"}`). Real failures keep the existing path: 6 tries
  with exponential back-off, then `UNDELIVERED`, the dead-letter state the duty officer sees. The relay sends
  one message at a time per replica today, so the bulkhead is the cap for when sends run in parallel.
- **Outbox in crew-ops-api: built.** crew-ops-api used to send `recovery.requested.v1` and
  `rules.changed.v1` to Kafka inside its database transaction. A send that succeeded followed by a failed
  commit would announce a rule set that roster-service adopts with no recorded four-eyes
  approval. Both events are now written to `ops.outbox_event` in the same transaction as the scenario or
  approval and published by `OpsOutboxRelay` (at-least-once, in id order, one replica at a time), the same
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

## Console API additions (crew-ops-api)

- **Life of a scenario.** `REQUESTED` (the solver was asked), `OPTIONS_READY`, `APPLYING` (an approved plan is on its
  way to roster-service; reject, resolve and a second approval get 409), `APPLIED`, `REJECTED`, `NO_LEGAL_PLAN` and
  `EXPIRED`: the solver gave no answer by `SOLVE_GRACE` (2m) after the deadline. When roster-service gives no answer
  to an approval the scenario is `OPTIONS_READY` again; approve the same plan once more to learn how it ended.
- **Plans belong to one roster version.** `recovery.options.v1` says for which version it was solved; an answer for
  another version than the scenario's is ignored. New plans replace the old ones; an old plan that a decision names
  is kept in the table but no longer shown or approved.
- `POST /api/v1/scenarios/{id}/resolve` asks for new plans in every state but `APPLYING` and `APPLIED`; the console
  shows **Ask for new plans** unless the solver is already at it.
- **When a cluster comes back.** A risk run does not open a scenario again for a cluster that was rejected or has no
  legal plan while the roster version is the same and no other crew is at risk, for `QUIET_PERIOD` (30m). A
  controller can ask for plans from the risk board at any time.
- An approval that roster-service cannot read as a change (400: a crew no longer holds the pairing, an unknown crew)
  answers 422 with outcome `INVALID_PLAN`, the `reason` and `resolve_required`. The console offers no approval for a
  plan without changes.
- `GET /api/v1/risks` marks a board as `stale` when it is older than `RISK_STALE_AFTER` (20m: one 15-minute cycle and
  the run's budget) and still returns its items.
- A `RULE_SET` change request is refused with 422, when it is made and again when it is approved, if that version is
  not in `roster.duty_rule_set`.
- `POST /api/v1/scenarios/{id}/reject` with `{"reason": "..."}` (role `controller`, reason 1 to 500
  characters). In one transaction it records a decision with outcome `REJECTED`, no option and the reason,
  moves the scenario to `REJECTED` and appends `SCENARIO_REJECTED` (decision id, reason) to the audit hash
  chain. No roster change is made. The answer reads like the scenario (`scenario_id`, `status`) and adds
  `decision_id`, `outcome`, `reason`, `decided_by`, `replayed` and the full `scenario`. A scenario that is
  already `APPLIED` or `REJECTED` gives 409; approving a rejected scenario gives 409 too. A rejected scenario
  can be re-solved (`/resolve`) and decided again.
- **Idempotency-Key (IETF draft 09)** on approve (required) and reject (optional; the console does not send
  one): the same key and request return the first answer with `"replayed": true`; the same key with another
  scenario, option or reason gives 422. roster-service's apply takes the option id as its key and accepts it
  in `Idempotency-Key` as well (crew-ops-api sends it).
- Approvals no longer depend on Redis: `idem:{key}` is a fast path, the unique key in `ops.decision` is the
  guard, so a Redis outage only costs the cache.

## Live feed (notification-service)

`/ws/notifications` is a plain WebSocket ([contract](../../contracts/live-feed.md)). The JWT comes in
`?access_token=` (only on this path; elsewhere a query token is ignored) or the Authorization header, and
must carry an ops role (`LIVE_ROLES` defaults: controller, scheduler, viewer, rules-owner, ml-owner). Each
message is `{"type": "roster.changed" | "risk.items" | "recovery.options" | "briefing.ready" | "heartbeat",
"data": {...}}`, the event as published on Kafka. Every replica reads those topics from the latest offset
in its own consumer group, so each console gets every notice whichever replica it is connected to.
Heartbeats go out every `LIVE_HEARTBEAT` (15s); a socket whose token has expired is closed with code 4401
and the console reconnects with a fresh token; a socket that cannot keep up is dropped (`crewops.notify.live.*`
metrics). `LIVE_ALLOWED_ORIGINS` (default `*`) limits the Origin.

The console falls back to `GET /api/v1/stream` (server-sent events from crew-ops-api: `risk`, `scenario`,
`briefing`) when the socket does not open, tries the socket again every minute, and reloads everything on each of
those tries, because the stream carries only what its own replica saw. It also reloads whenever a connection is back.

**Crew messages.** `GET /messages?crewId=` and `POST /acks/{messageId}` are for the crew member whose token has that
crew in its `crew_id` claim. `controller`, `scheduler` and `viewer` may read every crew's messages, `controller` and
`scheduler` may acknowledge for a crew. `X-Service-Token` is accepted only with `SERVICE_TOKEN_ENABLED=true` and has
no default value. A crew reads only about its own pairings: `roster.changed.v1` names the crews of each pairing with
a cancelled or added leg (`pairing_crews`).

## Prioritised load shedding (crew-ops-api)

A servlet filter counts the API requests running and refuses the least important first, with 429,
`Retry-After` and a problem body naming the priority. It is 429 and not 503 because the gateway takes a 503 for a
failing service: it would send a refused read again and count it against the breaker.

| Priority | Requests | Shed when running requests exceed |
|---|---|---|
| critical | approve, reject, re-solve, change-request approval (they also write the audit chain) | never |
| normal | other writes: open a scenario, raise a change request | `LOADSHED_NORMAL_LIMIT` (96) |
| low | reads: risk-board refresh, lists, details, audit reads | `LOADSHED_LOW_LIMIT` (48) |

The SSE stream, probes, metrics and docs are not counted. Admitted low and normal requests carry
`RateLimit-Policy: "reads";q=48;qu="concurrent-requests"` and `RateLimit: "reads";r=<free>`. Metrics:
`crewops_loadshed_shed_total{priority}`, `crewops_loadshed_in_flight`. `LOADSHED_ENABLED=false` turns it off;
`LOADSHED_RETRY_AFTER` (2s) sets the hint. Spring Framework 7's `@ConcurrencyLimit` (even with
`policy = REJECT`) caps one method without knowing the request mix, so it is not used for this.

## Workload identity (crew-ops-api → roster-service)

crew-ops-api authenticates to roster-service with a Keycloak **client-credentials** token for the service
account of client `crew-ops-api` (realm role `scheduler`), cached until shortly before it expires. In
Kubernetes the client proves itself with its projected service account token as a JWT client assertion,
which Keycloak 26.6 accepts, so no static secret is shared; the file is re-read for every token request
because the kubelet rotates it. A client secret works too. The shared `X-Service-Token` remains for local
Compose only, behind flags on both sides.

| Service | Variable | Default | Meaning |
|---|---|---|---|
| crew-ops-api | `ROSTER_AUTH_MODE` | `CLIENT_CREDENTIALS` | or `SERVICE_TOKEN` (Compose) |
| crew-ops-api | `OIDC_TOKEN_URI` | `http://localhost:8180/realms/crewops/protocol/openid-connect/token` | Keycloak token endpoint |
| crew-ops-api | `ROSTER_CLIENT_ID` | `crew-ops-api` | confidential client with a service account |
| crew-ops-api | `ROSTER_CLIENT_ASSERTION_FILE` | empty | e.g. `/var/run/secrets/tokens/keycloak` (projected token, audience = realm issuer) |
| crew-ops-api | `ROSTER_CLIENT_SECRET` | empty | used when no assertion file is set |
| crew-ops-api | `ROSTER_CLIENT_SCOPE` | empty | optional scope |
| crew-ops-api | `SERVICE_TOKEN` | empty | only with `ROSTER_AUTH_MODE=SERVICE_TOKEN` |
| roster-service, notification-service | `SERVICE_TOKEN_ENABLED` | `false` | accept `X-Service-Token` (Compose only) |
| roster-service, notification-service | `SERVICE_TOKEN` | empty | the shared token when enabled |

A failed token request counts as a roster-service failure for the breaker (502/503 to the console).

## Logs

Every service writes one JSON object per line to stdout (Spring Boot structured logging, ECS format;
`LOG_FORMAT=logstash` switches format, an empty `LOG_FORMAT` gives plain text). Lines carry `trace_id` and
`span_id` from the current trace and `correlation_id` from `X-Correlation-Id`, plus key-value fields such as
`scenario_id`, `decision_id` and `outcome`; `service.name` and `service.environment` (`DEPLOY_ENV`) are set.

With `OTEL_EXPORT_ENABLED=true` (the same switch as traces) logs are also sent over OTLP/HTTP to the
OpenTelemetry Collector (`OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, default `http://localhost:4318/v1/logs`) through
the OpenTelemetry Logback appender (`opentelemetry-logback-appender-1.0` 2.34.0-alpha, added by hand as
Spring Boot 4.2 does not attach it). MDC entries and key-value pairs become log attributes, and the log
records carry the trace context, so Loki or any OTLP backend can link logs to traces.

## Failure tests (Toxiproxy)

`*FailureIT` tests run in `mvn verify` with Toxiproxy (`org.testcontainers:testcontainers-toxiproxy`
2.0.5) between each service and its dependency:

| Test | Link cut or slowed | What must happen |
|---|---|---|
| `CrewOpsApiFailureIT` | PostgreSQL cut | 503 + `Retry-After` in under 5 s (not a hang), readiness DOWN, liveness UP, back after restore |
| `CrewOpsApiFailureIT` | Kafka cut | a four-eyes rule-set approval and a scenario open still succeed; both events wait in `ops.outbox_event` and reach Kafka after it returns |
| `CrewOpsApiFailureIT` | roster-service + 3 s latency | each call cut short by the time limiter (502 in under 2.5 s); then the breaker opens and answers 503 at once without calling |
| `CrewOpsApiFailureIT` | PostgreSQL cut for 16 s while plans arrive | the plans are stored once it is back |
| `RosterServiceFailureIT` | PostgreSQL cut | 503 fast, readiness DOWN, recovery |
| `RosterServiceFailureIT` | PostgreSQL cut for 16 s while a rule set is approved | the rule set is activated once it is back |
| `NotificationFailureIT` | Kafka cut | held messages keep being delivered; roster changes published meanwhile become PENDING then SENT after the link returns, one per crew |
| `RateLimiterFailureIT` (gateway) | Redis cut | requests let through and counted (fail-open), RateLimit headers back once Redis returns |

The image is the Maven/system property `toxiproxy.image`, default `shopify/toxiproxy:2.1.4` from Docker Hub
(ghcr.io is not reachable from every build machine). CI can use the current image with
`mvn verify -Dtoxiproxy.image=ghcr.io/shopify/toxiproxy:2.12.0`. When the image cannot be pulled the
failure tests are skipped with the reason, not failed. The roster stand-in runs on the build machine and is
reached through `host.testcontainers.internal` (image `testcontainers/sshd`).

## Patterns considered

Added: IETF RateLimit and Idempotency-Key headers, prioritised load shedding, workload identity with
Keycloak client credentials, Toxiproxy failure tests, structured logs with OTLP export. Resilience4j stays
for circuit breakers (Spring Framework 7 has retry and concurrency limits but no breaker).

Left out, each for one reason:

| Pattern | Why not here |
|---|---|
| DPoP (sender-constrained tokens) | No money moves; bearer tokens over TLS inside the cluster are enough for roster changes that the legality guard checks anyway |
| Kafka share groups | Redpanda (used locally) support is unconfirmed and share groups have no dead-letter support yet; our consumers are ordered, idempotent and short |
| Durable execution (DBOS, Temporal) | No multi-step flow needs compensation; an apply is one local transaction (see the saga note above) |
| Spring Modulith outbox | Both services already have a tested outbox table and relay |
| Istio ambient mesh | Optional and cluster-level; four Java services and a token check at every hop do not need a mesh to start with |
| `@ConcurrencyLimit` for shedding | Per method and priority-blind; the filter sees the whole request mix |

## Build and test

```bash
cd services/java
JAVA_HOME=/path/to/jdk-25 mvn -B verify
```

`verify` runs unit tests (Surefire, `*Test`, jqwik `*Properties`), integration tests (Failsafe, `*IT`,
including the Toxiproxy `*FailureIT` and a real WebSocket client test) against PostgreSQL, MongoDB, Redis
and Kafka in Testcontainers (Docker must be running), ArchUnit rules, and fails a module whose JaCoCo line
coverage is under 99 % (each module is at 100 % now). Reports: `*/target/site/jacoco/index.html`.

## Run locally

Defaults in each `application.yml` point at `localhost`: PostgreSQL `crewops`/`crewops` on 5432, MongoDB on
27017, Redis on 6379, Kafka on 9092, Keycloak realm `crewops` on 8180. Override with environment variables
such as `DB_URL`, `MONGO_URI`, `REDIS_HOST`, `KAFKA_BOOTSTRAP`, `OIDC_ISSUER_URI`, `ROSTER_SERVICE_URL`,
`OIDC_TOKEN_URI` and `MLFLOW_URL` (the gateway's variables are listed above). Without a Keycloak client for
crew-ops-api, run crew-ops-api with `ROSTER_AUTH_MODE=SERVICE_TOKEN SERVICE_TOKEN=dev` and roster-service
with `SERVICE_TOKEN_ENABLED=true SERVICE_TOKEN=dev`.

```bash
mvn -pl roster-service -am spring-boot:run
```

`../../tests/e2e/run_local.sh` runs all four services from their jars (with every Python service and the
Compose infrastructure) and replays a day end to end.

## Container images

Build from this folder so the parent POM and `crewops-common` are in the context:

```bash
docker build -f roster-service/Dockerfile -t crewops/roster-service .
docker build -f api-gateway/Dockerfile -t crewops/api-gateway .
```

A managed Kafka and Redis need no code: Spring reads the sign-in from `SPRING_KAFKA_SECURITY_PROTOCOL`,
`SPRING_KAFKA_PROPERTIES_SASL_*` and `SPRING_DATA_REDIS_URL` (`rediss://:<password>@<host>:<port>/0`), which the Helm chart
sets. Amazon MSK also needs its sign-in library: build the three services that use Kafka with
`--build-arg MAVEN_PROFILES=aws`.

Images run as user 10001 on `eclipse-temurin:25-jre` with Spring Boot's layered jar. Health:
`/actuator/health/liveness`, `/actuator/health/readiness`; metrics: `/actuator/prometheus`; API docs:
`/swagger-ui.html`.
