<!-- Author: Animesh Kumar Dubey -->

# Corridor Router: learned routing for cross-border payouts

[![CI](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml/badge.svg?branch=main)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![Python coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/corridor-router-python.json)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![Java coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/ani27051982/my-projects/badges/corridor-router-java.json)](https://github.com/ani27051982/my-projects/actions/workflows/corridor-router.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](../../LICENSE)

A payout platform that picks the partner and rail for each cross-border payment from India (INR to EUR, USD, GBP, AED and SGD). A static rule such as "cheapest quote wins" ignores that partners fail more at some hours, amounts and corridors, and every failure costs a retry, a support ticket and a late payment. Corridor Router learns which route is most likely to settle cheaply and quickly, keeps exploring safely, and proves offline that a new policy beats the current one before it serves traffic.

All data is synthetic. Partners, success curves and fees come from a seeded NumPy simulator; no real customer or bank data is used.

![Architecture as built](docs/architecture/hld.png)

## What it does

1. A merchant sends a payout to the **API gateway** (Spring Cloud Gateway) with an API key, or a signed client login from **Keycloak**, and an `Idempotency-Key`. The gateway checks the caller, applies limits per merchant and per address that all replicas share in **Redis**, and refuses extra load early. A replay returns the stored payout; the same key with a different body is refused with 409.
2. Compliance screens the beneficiary name against a test sanctions list, checks the corridor limit and requires a purpose code above 10,000. An `amount` is always what the beneficiary receives, in the target currency; nothing is converted from rupees here, and every answer and event names the currency in `amountCurrency`.
3. Each payout runs as a **durable saga** (DBOS Transact on PostgreSQL). A crash or a restart continues the same payout from its last finished step. The saga finds the routes that serve the corridor and amount, and asks the route policy service to choose one. If that service is slow or failing, a **circuit breaker** answers at once with the cheapest healthy route.
4. The policy is a **neural-linear contextual bandit**: a PyTorch network with success, cost and settlement-time heads, exported to **ONNX Runtime**, with **isotonic calibration** (scikit-learn) of the success probability and a Bayesian linear layer on its embedding for **Thompson sampling**. Its features include a **scikit-learn FX spread forecast** (gradient boosting, p50 and p90) and **shared partner health read from Feast**. It returns the chosen route and the **propensity of every route**, which the Java service stores with the decision.
5. The partner connector sends a signed ISO 20022 **pacs.008.001.08** message over **mutual TLS**, with a **breaker and a bulkhead per partner**. The signing key sits in a PKCS#12 file or in a hardware security module (PKCS#11). A clear refusal moves the payout to the next route, up to 3 attempts. **No answer is never treated as a refusal:** the saga asks the partner for the status, also after a 503 that a load balancer may have sent, and holds the payout for an operator if it stays unclear, so nobody is paid twice.
6. Every state change and its events are saved together in an **outbox**, then sent to **Kafka**. An outcome worker keeps **EWMA and CUSUM** health per route and pushes it to the **Feast** feature server (Redis), so every replica routes with the same view of partner health. An unreadable event goes to a dead-letter topic.
7. Free-text failures are mapped to ISO 20022 reason codes by rules, a **Hugging Face** sentence-embedding model (MiniLM) on CPU, or **vLLM** on a GPU. Uncertain codes go to a **review queue** that operators work through after signing in with **Keycloak**.
8. When a payout finishes, the outbox delivers an **HMAC-signed webhook** to the merchant, with retries, backoff and a breaker per receiver, so one dead receiver delays only itself. Webhooks do not wait for Kafka, and they only go to public addresses.
9. An FX worker compares the partners' live quotes with the published middle rate every minute, so the forecaster works from real spreads. Events and spreads go to **ClickHouse**, which feeds a **Parquet** training set without names or accounts, and a **weekly report** by mail (written by the LLM when it is on).
10. Offline, the trainer takes the exported traffic or simulated traffic, trains, calibrates and runs **IPS, SNIPS and doubly robust** evaluation with bootstrap intervals. Runs go to **MLflow**; a model whose doubly robust lower bound beats the logging policy and the static rule becomes the `candidate`. **Ray Tune** searches hyperparameters against the same gate, on one machine or a **KubeRay** cluster. The candidate can run in **shadow** or serve a **canary** share, and a person approves the `champion`.
11. **OpenTelemetry** carries traces to Jaeger, metrics to Prometheus and logs to **Loki**, with account numbers masked. Grafana shows them together, and **Alertmanager** mails an operator when a breaker opens, a payout is held or a payment is late.

## Results on held-out simulated traffic

The shipped model ([report](services/route-policy/models/report.json)) trained on 14,000 logged payouts, calibrated on the next 2,000 and was evaluated on the last 4,000. Partners have bad spells in this traffic, so the model learns that a falling health score means fewer settled payouts, and it moves traffic away.

| Policy | Off-policy DR estimate (95% interval) | True value in the simulator |
|---|---|---|
| Learned bandit | 0.317 (0.299 to 0.334) | 0.318 |
| Cheapest-quote rule | 0.269 (0.255 to 0.284) | 0.270 |
| Logging policy | 0.217 | 0.217 |
| Best possible (oracle) | | 0.333 |

- **FX spread forecaster:** mean error 3.2 bps, against 6.2 bps for last month's published average; the p90 forecast covers 90% of held-out spreads.
- **Calibration:** expected calibration error falls from 0.023 to 0.020; the Brier score is about the same (0.160 against 0.161).

The reward is settlement value minus cost and time penalties, with a penalty for failure ([rewards.py](services/route-policy/app/rewards.py)).

## Code by language

- **Java API gateway:** [source and tests](services/gateway-java/src)
- **Java payout API:** [source and tests](services/payout-api-java/src), [Flyway schema](services/payout-api-java/src/main/resources/db/migration), [Maven build](services/payout-api-java/pom.xml)
- **Python route policy, workers and ML:** [source](services/route-policy/app), [tests](services/route-policy/tests), [training](services/route-policy/app/train.py), [Ray Tune](services/route-policy/app/tune.py), [MLflow registry](services/route-policy/app/registry.py), [Feast definitions](services/route-policy/feature_repo), [outcome worker](services/route-policy/app/worker.py), [FX worker](services/route-policy/app/fx_worker.py), [analytics](services/route-policy/app/analytics.py)
- **Python partner simulator:** [five banks behind mutual TLS](services/partner-simulator/app), which check our signature and keep a ledger of what they paid
- **Local platform:** [Docker Compose](docker-compose.yml), [Keycloak realm](infra/keycloak/corridor-realm.json), [observability](infra/observability)
- **Whole-system tests:** [end to end](infra/e2e/check_stack.py), [load](infra/load), [failures](infra/faults/run_faults.py), [security scan](infra/scan)
- **Kubernetes and clouds:** [Helm chart with network policies](deploy/helm/corridor-router), [kind test](deploy/kind), Terraform for [AWS](deploy/terraform/aws), [Azure](deploy/terraform/azure) and [Google Cloud](deploy/terraform/gcp)

## Architecture documentation

- [Business problem and scope](docs/01-business-problem.md)
- [Technology choices](docs/02-technology-stack.md)
- [HLD](docs/03-hld.md)
- [LLD](docs/04-lld.md)
- [Development, testing and deployment](docs/05-delivery-and-deployment.md)
- [Recommended services on each cloud](docs/06-cloud-services.md)
- Deployment guides: [all clouds](docs/07-deploy-to-the-cloud.md), [AWS](docs/08-deploy-aws.md), [Azure](docs/09-deploy-azure.md), [Google Cloud](docs/10-deploy-gcp.md)
- As built: [HLD](docs/architecture/hld.png), [cloud deployment](docs/architecture/cloud-deployment.png), [components](docs/architecture/lld-components.png), [tables and events](docs/architecture/lld-tables-and-events.png), [payout flow](docs/architecture/lld-routing-sequence.png), [when a partner does not answer](docs/architecture/lld-no-answer.png), [payout states](docs/architecture/lld-payout-states.png)
- Original target design, kept for history and out of date where it differs from the pictures above: its routing sequence sends a timeout on to another partner, which the built system never does, because it could pay twice. Pictures: [HLD](docs/architecture/target-hld.png), [deployment](docs/architecture/target-deployment.png), [modules](docs/architecture/target-modules.png), [data model](docs/architecture/target-data-model.png), [routing sequence](docs/architecture/target-routing-sequence.png), [policy promotion](docs/architecture/target-promotion-sequence.png)

## What it covers, and what needs an outside party

| Area | Built and tested here | Needs something outside this repository |
|---|---|---|
| Entry | Gateway with caller check, shared rate limits, bulkhead, breakers, time limits | A domain name and its certificate |
| Payments | Idempotent API, compliance, crash-safe saga, cascade, status checks, held payouts, signed webhooks | Contracts with real banks; the connector already speaks mTLS, signed pacs.008 and pacs.002, tested against simulated banks |
| Signing keys | PKCS#12 file, and PKCS#11 tested with a software HSM | A hardware security module |
| Routing ML | Neural-linear bandit on ONNX Runtime, calibration, FX forecasts from live spreads, guardrails, shadow and canary | |
| Learning | Training on exported or simulated traffic, off-policy gate, Ray Tune, MLflow registry, optional KubeRay cluster | |
| Language models | Rules, Hugging Face MiniLM on CPU, weekly report | An NVIDIA GPU for vLLM |
| Data and events | PostgreSQL, outbox, Kafka with dead letters, Feast on Redis, ClickHouse, Parquet | |
| Platform | Docker Compose, Keycloak, traces, metrics, logs, alerts, Helm, Terraform for three clouds | Applying the Terraform in a real account, which only you can do |

## Run it locally

```bash
cd payments/corridor-router
docker compose up -d --build --wait
```

This starts 20 containers and needs about 10 GB of memory. Send a payout:

```bash
curl -s -X POST localhost:8088/api/v1/payouts \
  -H 'X-Api-Key: local-demo-key' -H 'Idempotency-Key: demo-0001' -H 'Content-Type: application/json' \
  -d '{"amount":2500,"sourceCurrency":"INR","targetCurrency":"EUR","purpose":"FAMILY",
       "beneficiaryName":"Asha Rao","beneficiaryAccount":"DE89370400440532013000"}'
```

The merchant pays in rupees, and Asha receives 2,500 euros: the amount is in the target currency.

| Address | What it shows |
|---|---|
| http://localhost:8088 | The API gateway, the only way in |
| http://localhost:3002 | Grafana: dashboard, logs and traces |
| http://localhost:16686 | Jaeger traces |
| http://localhost:9093 | Alerts |
| http://localhost:8025 | A test mailbox with the alert mails and the weekly report |

- **MLflow and a training run:** `docker compose --profile ml up -d mlflow trainer`, then open http://localhost:5000.
- **Training data and the weekly report:** `docker compose --profile reports run --rm dataset-export` and `docker compose --profile reports run --rm weekly-report`.
- **Hugging Face reason model:** set `WITH_HF=true` and `REASON_NORMALISER=hf` in `.env`.
- **vLLM:** needs an NVIDIA GPU; set `REASON_NORMALISER=vllm` and run `docker compose --profile gpu up -d`.
- **Real middle rates:** set `FX_FEED_URL` to the European Central Bank's daily file, as shown in `.env.example`.
- **Operator API:** sign in as `ops-demo` (local password `local-demo-only`) through the `corridor-ops-cli` client, then call `/api/v1/admin/reason-reviews` or `/api/v1/admin/payouts/held` with the bearer token.

## Deploy to a cloud

Follow the [deployment guide](docs/07-deploy-to-the-cloud.md). The Terraform in `deploy/terraform` creates the cluster and managed services on AWS, Azure or Google Cloud, and the Helm chart installs the services with the matching `values-<cloud>.yaml`. CI only formats and validates the Terraform; nothing is created in any cloud until you run `terraform apply` yourself.

## Testing

| Kind | What runs | Coverage gate |
|---|---|---|
| Unit and integration, payout API | 97 tests on real PostgreSQL and Kafka, with crash and restart of the saga | 99% lines and branches |
| Unit and integration, gateway | 20 tests on a real Redis | 99% lines and branches |
| Unit and integration, Python | 128 tests with real Redis, Kafka, ClickHouse, PostgreSQL, Feast and MLflow, and one more with the real Hugging Face model in CI | 99% lines and branches |
| Unit, partner simulator | 18 tests | 99% lines and branches |
| End to end and regression | About 45 checks on the whole platform: payout to webhook, held payout to alert mail, limits, sign-in, logs without names | |
| Load | 20 payouts a second for normal use and 60 at peak, then a check at the banks and in the database that nothing was lost or paid twice | |
| Failures | Routing model cut off, banks silent, payout API killed in the middle of a payment, database cut off, Redis cut off, Kafka cut off; each passes only when its alert arrives | |
| Security | Syft and Grype on every image, on each push and every Monday; `pip-audit` for Python | |
| Deployment | Helm schema checks and an install in kind, Terraform `fmt` and `validate` for three clouds | |

No source file is excluded from coverage. The [delivery document](docs/05-delivery-and-deployment.md) has the measured load results.

## Author

**Animesh Kumar Dubey** · [GitHub](https://github.com/ani27051982)
