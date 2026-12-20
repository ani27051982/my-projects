<!-- Author: Animesh Kumar Dubey -->

# High-level design

![As-built architecture](architecture/hld.png)

## Services

| Service | Language | Responsibility |
|---|---|---|
| payout-api | Java | Merchant API, API keys, idempotency, compliance, orchestration, partner adapter, webhooks, review queue, operator API (Keycloak), Kafka events |
| route-policy | Python | Route choice with propensities on ONNX Runtime, FX forecasts, rollout, reason normalisation, kill switch |
| outcome-worker | Python | Consumes attempt outcomes from Kafka and pushes route health to Feast |
| feature-server | Python | Feast online features (route health) backed by Redis |
| trainer and mlflow (`ml` profile) | Python | Training, tuning and the model registry |
| postgres, redis, kafka, keycloak | | Payout data, the online store, events and operator identities |
| otel-collector, jaeger, prometheus, grafana | | Traces, metrics and dashboards |
| vllm (`gpu` profile) | | LLM for reason normalisation |

## Split of responsibilities

Java owns money movement: it decides which routes are allowed, persists every decision before sending, and never lets the policy pick a route outside the allowed set. Python owns the decision: it ranks only the candidates Java sends and returns a probability for each.

## Failure handling

- **Policy service down or slow (800 ms timeout):** the Java service falls back to the cheapest-quote rule and records the decision as `rules-fallback`.
- **No model file:** the policy service routes by the rule and reports mode `rules-no-model`.
- **Kill switch on:** the policy service routes by the rule until it is turned off.
- **Partner soft failure:** the orchestrator asks for a new route, excluding the routes already tried.
- **Route marked down by the health monitor:** the policy excludes it while another route is available.
- **vLLM or Hugging Face model error:** the rules normaliser answers; a low-confidence answer goes to the review queue.
- **Feature server down:** each route policy replica uses its own health monitor.
- **Kafka down:** the payout result is already in PostgreSQL; the event is logged as unsent.
- **Merchant webhook down:** the delivery is retried with exponential backoff up to six times, then marked failed.

## Deployment

![Cloud deployment](architecture/cloud-deployment.png)

The same Helm chart runs on EKS, AKS and GKE, with managed PostgreSQL, Redis and Kafka from the Terraform. See the [deployment guide](07-deploy-to-the-cloud.md) and the [services table](06-cloud-services.md).

## Target design

The [original target architecture](architecture/target-hld.png) is now mostly built. What remains is listed in the README under "Implemented now and still planned".

[Back to the project](../README.md)
