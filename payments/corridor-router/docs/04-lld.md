<!-- Author: Animesh Kumar Dubey -->

# Low-level design

![Components](architecture/lld-components.png)

The flow of one payout:

![Payout flow](architecture/lld-routing-sequence.png)

## Route policy service (Python)

| Module | Role |
|---|---|
| `catalog.py` | Corridors, rails, partners, purposes and merchant tiers |
| `features.py` | Encodes the payout context and each route into one 33-value feature vector |
| `simulator.py` | Seeded corridor simulator with hidden success curves, bad spells of partners, fees and settlement times |
| `rewards.py` | Reward: settled value minus cost and time penalties, or a failure penalty |
| `model.py` | `RouteNet` with success, cost and time heads; training; Bayesian linear posterior on the embedding |
| `policy.py` | NumPy inference, Thompson sampling, propensities by 256 Monte Carlo draws, 2% uniform exploration, safe-exploration filter |
| `ope.py` | IPS, SNIPS, doubly robust, vectorised bootstrap intervals, promotion rule |
| `train.py` | Logs simulated traffic, trains, evaluates on a later time split, writes `policy.npz` and `report.json` |
| `health.py` | Thread-safe EWMA and one-sided CUSUM per route with ok, degraded and down states |
| `guardrails.py` | Applies exclusions, down routes, the kill switch and the no-model fallback |
| `reasons.py` | Rules and vLLM normalisers to ISO 20022 reason codes |
| `fx.py`, `fx_feed.py`, `fx_worker.py` | scikit-learn FX spread forecaster (p50 and p90); reads the published middle rate and the partners' quotes; stores the spreads every minute |
| `onnx_export.py`, `onnx_runtime.py` | Builds the ONNX graph from the weights; runs it with ONNX Runtime |
| `rollout.py` | Shadow and canary rollout of a candidate policy, by a hash of the payout id |
| `online_features.py` | Feast feature server client and shared health with local fallback |
| `resilience.py` | `Guard`: a breaker and a time limit around Feast, vLLM and other calls |
| `shared_state.py` | Kill switch and rollout kept in Redis, so every replica follows them |
| `security.py` | Checks the caller's Keycloak token: role `route-caller` or `route-admin` |
| `kafka.py`, `worker.py` | Kafka consumer that updates health and pushes it to Feast. It continues from the stored health after a restart, skips repeated events and results that arrive more than a minute late, sends unreadable ones to a dead-letter topic and commits only after the push |
| `clickhouse.py`, `analytics.py` | Batches every event into ClickHouse; a repeated event counts once |
| `dataset.py`, `weekly_report.py` | Parquet export without names or accounts; the Monday mail, with amounts and fees per currency |
| `registry.py` | MLflow logging, registration, approval and download |
| `tune.py` | Ray Tune search scored by the doubly robust lower bound |
| `telemetry.py` | Prometheus metrics and OpenTelemetry tracing |
| `main.py` | FastAPI endpoints |

### Exploration

Thompson sampling draws a residual reward for each route from the posterior and adds it to the heads' expected reward. Only routes whose predicted success is at least 0.2 and whose expected reward is within 0.15 of the best route can be explored: the 2% uniform share is split among them, which keeps their propensities positive for evaluation. Every other route gets probability 0 and so no new data. The evaluation counts such a route as a failure, so a new model cannot win on its own guess about it.

The health of a partner is one of the features. The training traffic has partners with bad spells, so the share of a route falls with its health score, long before the route counts as down.

### API

| Method and path | Purpose |
|---|---|
| `POST /v1/route` | Choose a route: request id, context, candidates, routes to exclude |
| `POST /v1/outcomes` | Record success or failure; returns route health and the ISO reason. A `HARD_FAILED` status, such as a closed account, does not count against the partner |
| `GET /v1/partners/health` | Health of every route seen |
| `POST /v1/reasons/normalise` | Map free text to an ISO 20022 code |
| `GET /v1/policy` | Policy version, mode and the evaluation report |
| `POST /v1/fx/forecast` | FX spread forecasts for candidate routes |
| `GET /metrics` | Prometheus metrics |
| `POST /v1/admin/kill-switch?enabled=` | Route by the rule until turned off (role `route-admin`) |
| `GET` and `POST /v1/admin/rollout`, `POST /v1/admin/rollout/promote` | Shadow, canary and promotion of the candidate (role `route-admin`) |

Every path except `/healthz`, `/metrics` and `GET /v1/policy` needs a Keycloak service token. The last one shows the version, the mode and the report, and nothing about payouts.

## Gateway (Java)

| Class | Role |
|---|---|
| `IdentityFilter` | Drops identity headers that callers send, asks for an API key or a bearer token, adds a trace id |
| `SecurityConfig` | Checks bearer tokens against Keycloak; admin paths need the `operator` role |
| `RateLimitConfig` | 10 payouts a second and 50 reads a second per caller, counted in Redis under a hash of the API key, or of the merchant that a token belongs to, however many tokens it fetches |
| `AddressLimitFilter` | A wider limit per address, read from the trusted part of `X-Forwarded-For` |
| `NewConnections` | Takes new connections on a thread of its own, so that they do not wait behind requests under load |
| `FallbackController` | A clear 503 with `Retry-After` when the payout API is failing; a POST is never repeated by the gateway |

## Payout API (Java)

| Package | Role |
|---|---|
| `api` | `PayoutController`, request validation, `PayoutView` with masked accounts, problem JSON errors |
| `security` | `ApiKeyFilter` with constant-time comparison, Keycloak tokens for merchants and operators |
| `payout` | Entities, repositories, `PayoutService` with request hashing for idempotency, `HeldPayoutService` |
| `compliance` | Name screening by token match, corridor limits, purpose codes |
| `saga` | `PayoutWorkflow` (durable steps), `PayoutSteps` (each step's own transaction), `SagaScheduler` (starts anything left behind) |
| `routing` | Route catalogue, `PolicyClient` with a service token, `PolicyGuard` breaker, `RouteSelector` with the rule fallback |
| `partner` | `Pacs008Mapper`, `HttpPartnerAdapter` (mTLS, signed messages, pacs.002 answers), `MessageSigner` (PKCS#12 or PKCS#11), `GuardedPartnerAdapter` (breaker and bulkhead per partner), `SimulatedPartnerAdapter` |
| `outbox` | `OutboxWriter` in the same transaction as the change, `OutboxRelay` that claims rows with `SKIP LOCKED` and sends outside the transaction, with batches of its own for Kafka and for webhooks |
| `webhook` | HMAC-SHA256 signing, a breaker per receiver, callback URL checks. Only a 2xx answer counts as delivered; redirects are not followed, and a host that leads to a private address is refused |
| `review` | Review queue for low-confidence reason codes |
| `admin` | Operator API: held payouts, reason reviews, kill switch and rollout, behind Keycloak's `operator` role |

### When a partner does not answer

![No answer](architecture/lld-no-answer.png)

![Payout states](architecture/lld-payout-states.png)

### Endpoints

| Method and path | Result |
|---|---|
| `POST /api/v1/payouts` | 201 with `Location`; 202 when the payout is still running after 3 seconds; 200 with `Idempotent-Replayed: true` on a replay; 409 on a key reused with another body |
| `GET /api/v1/payouts/{id}` | The payout with its decisions and attempts; 404 for another merchant's payout |
| `GET /api/v1/routes?corridor=&amount=` | Routes allowed for a corridor and amount |
| `GET /api/v1/admin/payouts/held` | Payouts whose partner never gave a clear answer |
| `POST /api/v1/admin/payouts/{id}/resolve` | An operator records what the bank confirmed: `SETTLED` or `NOT_SENT` |
| `GET /api/v1/admin/reason-reviews` | Open reviews (operator role) |
| `POST /api/v1/admin/reason-reviews/{id}/resolve` | Confirm or correct the code; updates the attempt |
| `POST /api/v1/admin/routing/kill-switch`, `GET` and `POST /api/v1/admin/routing/rollout` | Routing controls passed to the route policy |

`amount` is what the beneficiary receives, in the target currency. The service converts nothing: 2,500 for INR to EUR pays out 2,500 euros. The corridor limits, the 10,000 for a purpose code, the routes' limits and the fees are in the same currency. Answers, webhooks and events name it in `amountCurrency`.

Webhooks carry `X-Corridor-Signature: t=<unix seconds>,v1=<hex>`, where the hex is HMAC-SHA256 of `<seconds>.<body>` with the merchant's secret. There is no built-in secret: without `WEBHOOK_SIGNING_SECRET` the header is missing, and a merchant should refuse such a call.

### Data model

![Tables and events](architecture/lld-tables-and-events.png)

- `route`: catalogue with the fee schedule and the maximum amount.
- `payout`: unique per merchant and idempotency key, with a version for safe updates.
- `route_decision`: policy version, mode, propensities, chosen route and what the policy saw.
- `attempt`: message id, status (from `PREPARED` to a final state), partner reference, ISO reason, fee, latency and status checks.
- `outbox_event`: Kafka events and webhooks waiting to go out, with attempts and the next try.
- `held_resolution` and `reason_review`: what an operator decided, and who.
- The `dbos` schema holds the saga's finished steps.

[Back to the project](../README.md)
