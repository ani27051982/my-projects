<!-- Author: Animesh Kumar Dubey -->

# Low-level design

![Routing sequence as built](architecture/lld-routing-sequence.png)

## Route policy service (Python)

| Module | Role |
|---|---|
| `catalog.py` | Corridors, rails, partners, purposes and merchant tiers |
| `features.py` | Encodes the payout context and each route into one 32-value feature vector |
| `simulator.py` | Seeded corridor simulator with hidden success curves, fees and settlement times |
| `rewards.py` | Reward: settled value minus cost and time penalties, or a failure penalty |
| `model.py` | `RouteNet` with success, cost and time heads; training; Bayesian linear posterior on the embedding |
| `policy.py` | NumPy inference, Thompson sampling, propensities by 256 Monte Carlo draws, 2% uniform exploration, safe-exploration filter |
| `ope.py` | IPS, SNIPS, doubly robust, vectorised bootstrap intervals, promotion rule |
| `train.py` | Logs simulated traffic, trains, evaluates on a later time split, writes `policy.npz` and `report.json` |
| `health.py` | Thread-safe EWMA and one-sided CUSUM per route with ok, degraded and down states |
| `guardrails.py` | Applies exclusions, down routes, the kill switch and the no-model fallback |
| `reasons.py` | Rules and vLLM normalisers to ISO 20022 reason codes |
| `main.py` | FastAPI endpoints |

### Exploration

Thompson sampling draws a residual reward for each route from the posterior and adds it to the heads' expected reward. Only routes whose predicted success is at least 0.2 and whose expected reward is within 0.15 of the best route can be explored; the rest get probability only from the 2% uniform share, which keeps propensities positive for evaluation.

### API

| Method and path | Purpose |
|---|---|
| `POST /v1/route` | Choose a route: request id, context, candidates, routes to exclude |
| `POST /v1/outcomes` | Record success or failure; returns route health and the ISO reason |
| `GET /v1/partners/health` | Health of every route seen |
| `POST /v1/reasons/normalise` | Map free text to an ISO 20022 code |
| `GET /v1/policy` | Policy version, mode and the evaluation report |
| `POST /v1/admin/kill-switch?enabled=` | Route by the rule until turned off |

## Payout API (Java)

| Package | Role |
|---|---|
| `api` | `PayoutController`, request validation, `PayoutView` with masked accounts, problem JSON errors |
| `security` | `ApiKeyFilter`: constant-time key comparison, merchant id on the request |
| `payout` | Entities, repositories and `PayoutService` with request hashing for idempotency |
| `compliance` | Name screening by token match, corridor limits, purpose codes |
| `routing` | Route catalogue, `PolicyClient` and `RouteSelector` with the rule fallback |
| `orchestration` | `RouteOrchestrator`: attempts, cascade, fees, decisions with propensities |
| `partner` | `Pacs008Mapper` and `SimulatedPartnerAdapter` |

### Endpoints

| Method and path | Result |
|---|---|
| `POST /api/v1/payouts` | 201 with `Location`; 200 with `Idempotent-Replayed: true` on a replay; 409 on a key reused with another body |
| `GET /api/v1/payouts/{id}` | The payout with its decisions and attempts; 404 for another merchant's payout |
| `GET /api/v1/routes?corridor=&amount=` | Routes allowed for a corridor and amount |

### Data model

`route` (catalogue with fee schedule and maximum amount), `payout` (unique merchant and idempotency key), `route_decision` (policy version, mode, propensities, chosen route) and `attempt` (status, partner reference, ISO reason, fee, latency). The [target data model](architecture/target-data-model.png) adds policy versions, FX quotes and a reviewed reason mapping.

[Back to the project](../README.md)
