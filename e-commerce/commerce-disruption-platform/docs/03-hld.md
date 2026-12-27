<!-- Author: Animesh Kumar Dubey -->

# High-Level Design

> Everything on this page is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI but has never been applied to a real cloud account; see the [cloud deployment guide](07-cloud-deployment.md).

![Architecture as built](architecture/hld.png)

## System boundary

The platform supports decisions over synthetic or explicitly authorized commerce events. External commerce systems stay the source of truth. The platform reads their events and recommends; it has no way to change an order, stock or a shipment.

## Services

| Service | Language | Responsibility |
|---|---|---|
| gateway | Java | The only way in, for the console and the API: token check, limits, breaker, bulkhead, time limits, live progress |
| console | React | Cases, live investigations, evidence, decisions, outcomes, knowledge documents |
| api-java | Java | Cases, event intake, investigations as jobs, policy checks, approvals, outcomes, knowledge saga, outbox |
| agent-service | Python | Triage and anomaly score per event, risk score, forecast, simulation, and the search index |
| investigation-worker | Python | The agents. Reads requests from Kafka and sends progress and results back |
| drift-monitor | Python | Compares recent events, model inputs and forecast errors with what the models were built for |
| learn, lora (jobs) | Python | New model versions from closed cases |
| ai-gateway | | Holds the model keys, routes to the first or second model, counts tokens |
| reference-model | Python | A scripted stand-in model, for tests and for a first look without a key |
| postgres, redis, kafka, qdrant, keycloak | | Decisions and checkpoints; limits and keys; events; evidence; identities |
| otel-collector, jaeger, prometheus, loki, alertmanager, grafana | | Traces, metrics, logs, alerts and the dashboard |

## Split of responsibilities

- **Java owns every decision that counts.** It takes the tenant from the signed token, checks who may do what, applies the policy, and stores the result. No model can go around it.
- **Python owns advice.** It ranks, forecasts and recommends. If it is down, events are still stored and people can still decide.
- **Models get as little as possible.** Text from events and documents is passed as quoted evidence, never as instructions.

## Failure handling

| What breaks | What happens | Alert |
|---|---|---|
| Triage slow or down (5 s limit) | Its breaker opens and events are stored without triage. Kafka keeps moving | `TriageBreakerOpen` |
| Search index away during an upload | The knowledge saga tries again for about ten minutes, eight times in all. The old version stays in use until the new one is ready | `KnowledgeBreakerOpen`, `KnowledgeSagaStuck` |
| First model fails | The second one answers | `ModelFailover` |
| Both models fail | From the start: the investigation ends as `FAILED` with `MODEL_UNAVAILABLE`. Later: the step is recorded as a gap, and an investigation without enough evidence says so; without a model for the synthesis it ends as `FAILED` too | `InvestigationsFailing` |
| Worker stops during an investigation | Another worker, or the same one after its restart, continues from the last checkpoint. Finished steps are not paid for again | `ServiceDown` |
| No result after 10 minutes | The investigation ends as failed, and the analyst can start again | `InvestigationsFailing` |
| Kafka away | The API goes on. Messages wait in the outbox, and those about one case go out in order later | `OutboxNotDraining` |
| PostgreSQL away | The API answers `503` and asks to try again. Events and finished investigations wait in Kafka until it is back. A result that waited longer than the ten minutes of its investigation is still stored, unless the case has a newer one | |
| API away or overloaded | The gateway answers at once with a clear message and `Retry-After`; reads are tried again, writes never | `ServiceDown`, `SlowApi` |
| Redis away | The gateway lets calls through without counting them | `RateLimitsOff` |
| A company uses too many tokens | Its next investigation stops with a clear reason; others are not affected | |

The [failure tests](../infra/faults/run_faults.py) break these things on the running platform. They pass only when the work ends correctly and the alert arrives.

## Data and trust boundaries

- The gateway checks each token, and every service checks it again. Tenant and roles come only from the token.
- Java calls Python with its own short-lived token. A user's token is refused there, even an administrator's.
- Qdrant filters by tenant and by the version in use on every search.
- Only the AI gateway has model keys. Logs carry no tokens, keys or e-mail addresses; the collector removes what slips through.
- Every decision keeps the policy version, the cost, the reason and the investigation the approver saw.

## Deployment

The same Helm chart runs on EKS, AKS and GKE with managed PostgreSQL, Redis and Kafka from the Terraform. The Kubernetes Gateway API carries public traffic to the gateway service, and network policies allow only the connections in the picture. See the [cloud deployment guide](07-cloud-deployment.md).

[Back to the project](../README.md)
