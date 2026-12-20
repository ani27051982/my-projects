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

1. A merchant sends a payout with an API key and an `Idempotency-Key`, and can give a `callbackUrl` for status webhooks. A replay returns the stored payout; the same key with a different body is refused with 409.
2. Compliance screens the beneficiary name against a test sanctions list, checks the corridor limit and requires a purpose code above 10,000.
3. The Java orchestrator finds the routes that serve the corridor and amount, and asks the route policy service to choose one.
4. The policy is a **neural-linear contextual bandit**: a PyTorch network with success, cost and settlement-time heads, exported to **ONNX Runtime**, with **isotonic calibration** (scikit-learn) of the success probability and a Bayesian linear layer on its embedding for **Thompson sampling**. Its features include a **scikit-learn FX spread forecast** (gradient boosting, p50 and p90) and **shared partner health read from Feast**. It returns the chosen route and the **propensity of every route**, which the Java service stores with the decision.
5. The partner adapter builds an ISO 20022 **pacs.008.001.08** message and sends it to a simulated partner. A soft failure cascades to the next route, up to 3 attempts; a hard failure stops at once.
6. Every attempt is published to **Kafka**. An outcome worker keeps **EWMA and CUSUM** health per route and pushes it to the **Feast** feature server (Redis), so every replica routes with the same view of partner health.
7. Free-text failures are mapped to ISO 20022 reason codes by rules, a **Hugging Face** sentence-embedding model (MiniLM) on CPU, or **vLLM** on a GPU. Uncertain codes go to a **review queue** that operators work through after signing in with **Keycloak**.
8. When a payout finishes, an outbox table delivers an **HMAC-signed webhook** to the merchant, with retries and backoff.
9. Offline, the trainer logs simulated traffic, trains, calibrates and runs **IPS, SNIPS and doubly robust** evaluation with bootstrap intervals. Runs go to **MLflow**; a model whose doubly robust lower bound beats the logging policy and the static rule becomes the `candidate`. **Ray Tune** searches hyperparameters against the same gate. The candidate can run in **shadow** or serve a **canary** share, and a person approves the `champion`.
10. **OpenTelemetry** traces both services into Jaeger, Prometheus scrapes their metrics, and a Grafana dashboard shows decisions, exploration, partner success and reason codes.

## Results on held-out simulated traffic

The shipped model ([report](services/route-policy/models/report.json)) trained on 14,000 logged payouts, calibrated on the next 2,000 and was evaluated on the last 4,000.

| Policy | Off-policy DR estimate (95% interval) | True value in the simulator |
|---|---|---|
| Learned bandit | 0.377 (0.359 to 0.395) | 0.370 |
| Cheapest-quote rule | 0.344 (0.332 to 0.358) | 0.337 |
| Logging policy | 0.283 | 0.279 |
| Best possible (oracle) | | 0.387 |

- **FX spread forecaster:** mean error 3.2 bps, against 6.2 bps for last month's published average; the p90 forecast covers 90% of held-out spreads.
- **Calibration:** expected calibration error falls from 0.031 to 0.025; the Brier score is about the same (0.122 against 0.123).

The reward is settlement value minus cost and time penalties, with a penalty for failure ([rewards.py](services/route-policy/app/rewards.py)).

## Code by language

- **Python route policy and ML:** [source](services/route-policy/app), [tests](services/route-policy/tests), [training](services/route-policy/app/train.py), [Ray Tune](services/route-policy/app/tune.py), [MLflow registry](services/route-policy/app/registry.py), [Feast definitions](services/route-policy/feature_repo), [outcome worker](services/route-policy/app/worker.py), images for [serving](services/route-policy/Dockerfile), [training](services/route-policy/Dockerfile.train) and the [feature server](services/route-policy/Dockerfile.features)
- **Java payout API:** [source and tests](services/payout-api-java/src), [Flyway schema](services/payout-api-java/src/main/resources/db/migration), [Maven build](services/payout-api-java/pom.xml), [container](services/payout-api-java/Dockerfile)
- **Local platform:** [Docker Compose](docker-compose.yml), [Keycloak realm](infra/keycloak/corridor-realm.json), [observability and Grafana dashboard](infra/observability), [end-to-end check](infra/e2e/check_stack.py)
- **Kubernetes and clouds:** [Helm chart with network policies](deploy/helm/corridor-router), [kind test](deploy/kind), Terraform for [AWS](deploy/terraform/aws), [Azure](deploy/terraform/azure) and [Google Cloud](deploy/terraform/gcp)

## Architecture documentation

- [Business problem and scope](docs/01-business-problem.md)
- [Technology choices](docs/02-technology-stack.md)
- [HLD](docs/03-hld.md)
- [LLD](docs/04-lld.md)
- [Development, testing and deployment](docs/05-delivery-and-deployment.md)
- [Recommended services on each cloud](docs/06-cloud-services.md)
- Deployment guides: [all clouds](docs/07-deploy-to-the-cloud.md), [AWS](docs/08-deploy-aws.md), [Azure](docs/09-deploy-azure.md), [Google Cloud](docs/10-deploy-gcp.md)
- As built: [HLD](docs/architecture/hld.png), [cloud deployment](docs/architecture/cloud-deployment.png), [routing sequence](docs/architecture/lld-routing-sequence.png)
- Original target design: [HLD](docs/architecture/target-hld.png), [deployment](docs/architecture/target-deployment.png), [modules](docs/architecture/target-modules.png), [data model](docs/architecture/target-data-model.png), [routing sequence](docs/architecture/target-routing-sequence.png), [policy promotion](docs/architecture/target-promotion-sequence.png)

## Implemented now and still planned

| Area | Implemented now | Still planned |
|---|---|---|
| Routing ML | Neural-linear bandit on ONNX Runtime, calibration, FX forecaster feature, guardrails, kill switch, shadow and canary | Forecasts from live FX feeds instead of the simulator |
| Learning | PyTorch training, NumPy OPE gate, Ray Tune, MLflow registry with candidate and champion, nightly CronJob | A KubeRay cluster in the chart for larger searches |
| Language models | Rules, Hugging Face MiniLM on CPU, vLLM with JSON schema on GPU, review queue | A weekly operations report written by the LLM |
| Payments | Idempotent API, compliance, cascade, pacs.008, signed webhooks with retries | Real partner connectors with mTLS and HSM message signing |
| Data and events | PostgreSQL, Kafka events, Feast on Redis | ClickHouse analytics and Parquet training sets |
| Platform | Docker Compose, Keycloak, OpenTelemetry, Prometheus, Grafana, Helm with network policies, Terraform for three clouds | Applying the Terraform in a real account, which only you can do |

## Run it locally

```bash
cd payments/corridor-router
docker compose up -d --build --wait postgres redis kafka keycloak jaeger otel-collector prometheus \
  feature-server route-policy outcome-worker payout-api grafana
python3 infra/e2e/check_stack.py
```

Grafana is at http://localhost:3002 and Jaeger at http://localhost:16686. Send a payout yourself:

```bash
curl -s -X POST localhost:8080/api/v1/payouts \
  -H 'X-Api-Key: local-demo-key' -H 'Idempotency-Key: demo-0001' -H 'Content-Type: application/json' \
  -d '{"amount":2500,"sourceCurrency":"INR","targetCurrency":"EUR","purpose":"FAMILY",
       "beneficiaryName":"Asha Rao","beneficiaryAccount":"DE89370400440532013000"}'
```

- **MLflow and a training run:** `docker compose --profile ml up -d mlflow trainer`, then open http://localhost:5000.
- **Hugging Face reason model:** set `WITH_HF=true` and `REASON_NORMALISER=hf` in `.env`.
- **vLLM:** needs an NVIDIA GPU; set `REASON_NORMALISER=vllm` and run `docker compose --profile gpu up -d`.
- **Operator API:** sign in as `ops-demo` (local password `local-demo-only`) through the `corridor-ops-cli` client, then call `/api/v1/admin/reason-reviews` with the bearer token.

## Deploy to a cloud

Follow the [deployment guide](docs/07-deploy-to-the-cloud.md). The Terraform in `deploy/terraform` creates the cluster and managed services on AWS, Azure or Google Cloud, and the Helm chart installs the services with the matching `values-<cloud>.yaml`. CI only formats and validates the Terraform; nothing is created in any cloud until you run `terraform apply` yourself.

## Testing

- **Python:** 63 tests at about 99% line coverage, including NumPy against PyTorch and ONNX Runtime parity, real MLflow, Ray Tune and Feast client checks; CI also runs the real Hugging Face model.
- **Java:** 31 tests at about 98% line coverage; the integration test runs the application on embedded PostgreSQL with a stub policy server, Keycloak-style tokens and a webhook receiver.
- **Helm:** lint and Kubernetes schema checks for every values file, then an install in a kind cluster that routes a payout.
- **Terraform:** `fmt` and `validate` for all three clouds.
- **End to end:** the full Docker Compose platform, checked from payout to Kafka, Feast, Keycloak, webhooks, Jaeger and Prometheus.

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
