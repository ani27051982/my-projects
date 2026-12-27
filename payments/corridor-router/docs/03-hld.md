<!-- Author: Animesh Kumar Dubey -->

# High-level design

![As-built architecture](architecture/hld.png)

## Services

| Service | Language | Responsibility |
|---|---|---|
| gateway | Java | The only way in: routes, caller check, limits per merchant and address, bulkhead, breakers, time limits |
| payout-api | Java | Idempotency, compliance, the payout saga, partner connector, outbox, held payouts, review queue, operator API |
| route-policy | Python | Route choice with propensities on ONNX Runtime, FX forecasts, rollout, reason normalisation, kill switch |
| outcome-worker | Python | Consumes attempt outcomes from Kafka and pushes route health to Feast |
| fx-worker | Python | Compares the partners' quotes with the published middle rate every minute |
| analytics | Python | Writes every event to ClickHouse |
| weekly-report, dataset-export (`reports` profile, CronJobs in Kubernetes) | Python | The Monday report and the Parquet training set |
| feature-server | Python | Feast online features (route health) backed by Redis |
| partner-simulator | Python | Five banks with mutual TLS, signature checks and a ledger, for tests and local use |
| trainer and mlflow (`ml` profile) | Python | Training, tuning and the model registry |
| postgres, redis, kafka, clickhouse, keycloak | | Payouts, shared limits and features, events, analytics, identities |
| otel-collector, jaeger, prometheus, loki, alertmanager, grafana | | Traces, metrics, logs, alerts and dashboards |
| vllm (`gpu` profile) | | LLM for reason normalisation and the weekly summary |

## Split of responsibilities

Java owns money movement: it decides which routes are allowed, persists every decision before sending, and never lets the policy pick a route outside the allowed set. Python owns the decision: it ranks only the candidates Java sends and returns a probability for each.

## Failure handling

| What breaks | What happens | What an operator sees |
|---|---|---|
| Route policy down or slow (800 ms limit) | Its breaker opens and the payout takes the cheapest route whose partner is healthy, recorded as `rules-fallback` | Alert: routing model unavailable |
| A partner refuses, or answers 401, 403 or 429 | The saga asks for a new route, without the ones already tried | Partner success on the dashboard |
| A partner does not answer, or answers with a server error such as 503 | The saga asks for the status seven times over about 20 minutes. If it stays unclear, the payout is held; it is never sent elsewhere on a guess | Alert: payout held |
| A partner keeps failing | Its breaker opens and its health turns to down. A small share of low-value payouts keeps testing it, and the first success brings it back | Alert: partner breaker open |
| The payout API stops in the middle of a payment | Another start continues the saga from the last finished step, with the same message id | Nothing to do |
| PostgreSQL away | New payouts get a clear 503 with `Retry-After`; nothing is accepted that can't be saved | Alert: payout API errors |
| Redis away | The gateway lets calls through without limits, and each route policy uses its own health view | Alert: rate limits off |
| Kafka away | Payouts and webhooks go on; events wait in the outbox. They go out later in any order, and the outcome worker leaves out results more than a minute older than the newest one of the route | Alert: outbox waiting |
| A merchant's webhook receiver down | A breaker per host pauses only that receiver, with six tries over time | Alert: webhooks given up |
| vLLM or Hugging Face model error | The rules normaliser answers; an uncertain answer goes to the review queue | Reasons sent to review on the dashboard |
| Too much load | The gateway answers 429 per merchant and 503 when its bulkhead is full, before the payout API suffers | Rate-limited calls on the dashboard |

The [failure tests](../infra/faults/run_faults.py) break these connections on the running platform and pass only when the payouts end correctly and the alert arrives.

## Deployment

![Cloud deployment](architecture/cloud-deployment.png)

The same Helm chart runs on EKS, AKS and GKE, with managed PostgreSQL, Redis and Kafka from the Terraform. The Kubernetes Gateway API carries public traffic to the gateway service, and network policies let each pod be called only by the ones that call it in the picture (on AWS and Azure the gateway accepts the whole private network, where the load balancer is). See the [deployment guide](07-deploy-to-the-cloud.md) and the [services table](06-cloud-services.md).

[Back to the project](../README.md)
