<!-- Author: Animesh Kumar Dubey -->

# Corridor Router: learned routing for cross-border payouts

[![CI](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![Python coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/corridor-router-python.json)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![Java coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/corridor-router-java.json)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](../../LICENSE)

A payout platform that picks the partner and rail for each cross-border payment from India (INR to EUR, USD, GBP, AED and SGD). A static rule such as "cheapest quote wins" ignores that partners fail more at some hours, amounts and corridors, and every failure costs a retry, a support ticket and a late payment. Corridor Router learns which route is most likely to settle cheaply and quickly, keeps exploring safely, and proves offline that a new policy beats the current one before it serves traffic.

All data is synthetic. Partners, success curves and fees come from a seeded NumPy simulator; no real customer or bank data is used.

![As-built architecture](docs/architecture/hld.png)

## What it does

1. A merchant sends a payout with an API key and an `Idempotency-Key`. A replay returns the stored payout; the same key with a different body is refused with 409.
2. Compliance screens the beneficiary name against a test sanctions list, checks the corridor limit and requires a purpose code above 10,000.
3. The Java orchestrator finds the routes that serve the corridor and amount, and asks the route policy service to choose one.
4. The policy is a **neural-linear contextual bandit**: a PyTorch network with success, cost and settlement-time heads, exported to NumPy, plus a Bayesian linear layer on its embedding for **Thompson sampling**. It returns the chosen route and the **propensity of every route**, which the Java service stores with the decision.
5. The partner adapter builds an ISO 20022 **pacs.008.001.08** message and sends it to a simulated partner. A soft failure (timeout, partner busy) cascades to the next route, up to 3 attempts; a hard failure (closed account) stops at once.
6. Each outcome updates an **EWMA and CUSUM** health monitor per route, and free-text failures are mapped to ISO 20022 reason codes by rules, or by a **vLLM** server with JSON-schema output when enabled.
7. Offline, a trainer logs simulated traffic, trains the heads, and runs **IPS, SNIPS and doubly robust** off-policy evaluation with bootstrap intervals. A model ships only if the lower bound of its doubly robust value beats both the logging policy and the static rule.

## Results on held-out simulated traffic

The shipped model ([report](services/route-policy/models/report.json)) was trained on 16,000 logged payouts and evaluated on the next 4,000.

| Policy | Off-policy DR estimate (95% interval) | True value in the simulator |
|---|---|---|
| Learned bandit | 0.394 (0.378 to 0.409) | 0.388 |
| Cheapest-quote rule | 0.356 (0.343 to 0.368) | 0.355 |
| Logging policy | 0.290 | 0.293 |
| Best possible (oracle) | | 0.402 |

The reward is settlement value minus cost and time penalties, with a penalty for failure ([rewards.py](services/route-policy/app/rewards.py)).

## Code by language

- **Python route policy:** [source](services/route-policy/app), [tests](services/route-policy/tests), [training CLI](services/route-policy/app/train.py), [container](services/route-policy/Dockerfile)
- **Java payout API:** [source and tests](services/payout-api-java/src), [Flyway schema](services/payout-api-java/src/main/resources/db/migration/V1__payouts.sql), [Maven build](services/payout-api-java/pom.xml), [container](services/payout-api-java/Dockerfile)
- **Local platform:** [Docker Compose](docker-compose.yml), [end-to-end check](infra/e2e/check_stack.py)

## Architecture documentation

- [Business problem and scope](docs/01-business-problem.md)
- [Technology choices](docs/02-technology-stack.md)
- [HLD](docs/03-hld.md)
- [LLD](docs/04-lld.md)
- [Development, testing and deployment](docs/05-delivery-and-deployment.md)
- As built: [HLD](docs/architecture/hld.png), [routing sequence](docs/architecture/lld-routing-sequence.png)
- Target design: [HLD](docs/architecture/target-hld.png), [deployment](docs/architecture/target-deployment.png), [modules](docs/architecture/target-modules.png), [data model](docs/architecture/target-data-model.png), [routing sequence](docs/architecture/target-routing-sequence.png), [policy promotion](docs/architecture/target-promotion-sequence.png)

## Implemented now and planned

| Area | Implemented now | Planned in the target design |
|---|---|---|
| Routing policy | Neural-linear bandit, Thompson sampling, guardrails, kill switch | ONNX Runtime serving, FX cost forecaster as a feature |
| Learning | PyTorch training and NumPy OPE on simulated logs, promotion gate | Ray Train and Tune, MLflow registry, shadow and canary rollout |
| Payments | Idempotent payout API, compliance checks, cascade, pacs.008 mapping | Status webhooks, quotes, real partner connectors with mTLS and HSM signing |
| Reasons | Rules to ISO 20022 codes; vLLM path with schema output and fallback | Review queue for low-confidence mappings, weekly ops report |
| Data | PostgreSQL with decisions and propensities | Kafka events, Redis and Feast online features, ClickHouse analytics |
| Platform | Docker Compose, CI with coverage gates and an end-to-end check | Keycloak, Kubernetes with Helm, OpenTelemetry dashboards |

## Run it locally

```bash
cd payments/corridor-router
docker compose up -d --build --wait postgres route-policy payout-api
python3 infra/e2e/check_stack.py
```

Send a payout yourself:

```bash
curl -s -X POST localhost:8080/api/v1/payouts \
  -H 'X-Api-Key: local-demo-key' -H 'Idempotency-Key: demo-0001' -H 'Content-Type: application/json' \
  -d '{"amount":2500,"sourceCurrency":"INR","targetCurrency":"EUR","purpose":"FAMILY",
       "beneficiaryName":"Asha Rao","beneficiaryAccount":"DE89370400440532013000"}'
```

The vLLM reason normaliser needs an NVIDIA GPU: set `REASON_NORMALISER=vllm` in `.env` and run `docker compose --profile gpu up -d`. Without it, the rules normaliser is used.

Retrain the policy on CPU:

```bash
cd services/route-policy
pip install -r requirements-train.txt --extra-index-url https://download.pytorch.org/whl/cpu
python -m app.train --rows 20000 --out models
```

## Testing

- Python: 43 tests, 100% line coverage, including a check that the NumPy inference matches PyTorch.
- Java: 22 tests, 98% line coverage; the integration test runs the whole application against embedded PostgreSQL and a stub policy server.
- CI fails below 90% line coverage in either language, then runs the end-to-end check against the Docker Compose stack.

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
