<!-- Author: Animesh Kumar Dubey -->

# High-level design

![As-built architecture](architecture/hld.png)

## Services

| Service | Language | Responsibility |
|---|---|---|
| payout-api | Java | Merchant API, API-key check, idempotency, compliance, orchestration, partner adapter, persistence |
| route-policy | Python | Route choice with propensities, partner health, reason normalisation, kill switch |
| postgres | | Payouts, route decisions, attempts and the route catalogue |
| vllm (optional) | | LLM for reason normalisation, started with the `gpu` profile |

## Split of responsibilities

Java owns money movement: it decides which routes are allowed, persists every decision before sending, and never lets the policy pick a route outside the allowed set. Python owns the decision: it ranks only the candidates Java sends and returns a probability for each.

## Failure handling

- **Policy service down or slow (800 ms timeout):** the Java service falls back to the cheapest-quote rule and records the decision as `rules-fallback`.
- **No model file:** the policy service routes by the rule and reports mode `rules-no-model`.
- **Kill switch on:** the policy service routes by the rule until it is turned off.
- **Partner soft failure:** the orchestrator asks for a new route, excluding the routes already tried.
- **Route marked down by the health monitor:** the policy excludes it while another route is available.
- **vLLM error or low confidence:** the rules normaliser answers.

## Target design

The [target architecture](architecture/target-hld.png) adds an FX cost forecaster, Kafka events, online features, Ray training, an MLflow registry with shadow and canary rollout, and a deployment split across CPU and GPU pools ([deployment](architecture/target-deployment.png)).

[Back to the project](../README.md)
