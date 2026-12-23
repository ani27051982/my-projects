<!-- Author: Animesh Kumar Dubey -->

# Development, Testing, and Deployment

## Local development

The whole platform starts with `docker compose up -d --build --wait` and needs no key: a scripted model answers for the agents. The [README](../README.md#try-it-yourself) walks through it. The commands for each part's own tests are in the [table there](../README.md#tests).

## Tests

| Suite | What it covers |
|---|---|
| Gateway | Routes, limits per address, person and company, tokens, headers, breaker, bulkhead, time limits, Redis away |
| Java API | Every endpoint and role, tenants kept apart, idempotency, policy, second person, investigations as jobs, outbox order and repeats, both breakers, the knowledge saga interrupted between any two steps, migrations from the previous version |
| Agents | Every path of the agents' graph, time limits, budgets, failover, retrieval, every model, learning and promotion, drift. Real Kafka, PostgreSQL and Qdrant are started for a worker that is killed and continues |
| Console | Every screen by role, the live stream with lost connections, refused decisions, documents |
| Agent evaluation | Eight fixed cases, among them a prompt injection and evidence of another tenant |
| Real models | Embeddings, zero-shot triage and the reranker from Hugging Face, on CPU, in CI |
| End to end | [check_platform.py](../infra/e2e/check_platform.py) on the whole platform. It also guards the first version's behaviour against regressions |
| Load | [run_load.py](../infra/load/run_load.py): 40 people and 50 events a second, then three times that; 30 investigations at once; afterwards the database must hold everything exactly once |
| Failures | [run_faults.py](../infra/faults/run_faults.py): triage silent, first model failing, worker killed, index cut, Kafka cut. Each must end correctly and raise its alert |
| Security | A software list and a scan of every image; accepted findings need a reason and an end date in [grype.yaml](../infra/scan/grype.yaml) |

Coverage has a 99% gate for lines and for branches in each of the four parts.

### Measured results

Measured on one machine with 4 CPUs that ran the load generator and every container together, with the scripted model:

| Load | Result |
|---|---|
| 40 people opening and reading cases, with 50 events a second | 95% of requests answered within 49 ms |
| Three times that | 95% within 48 ms; the last of 19,495 events was stored 2 s after the stream ended |
| Whole run | 39,152 requests, no unplanned answer; every case and every event stored exactly once |
| 30 investigations at the same moment | All accepted at once and finished within 32 s; triage of new events stayed at 95% within 15 ms |

| Failure | What people get |
|---|---|
| Triage does not answer | Events are stored without triage, and get it when it is back |
| The first model fails | The second model answers |
| A worker is killed in the middle | Another one continues from the last checkpoint |
| The search index is cut off | The old text stays in use; the upload finishes later |
| Kafka is cut off | Requests are saved and sent when it is back |

Each failure raised its alert, and nothing was lost or done twice. A real model's answer time and cost are not part of these figures.

## Kubernetes

[deploy/](../deploy/) has the chart. CI installs it in a kind cluster with all services and runs an investigation in it, from the public address to the stored result. The chart has a gateway (the only service reachable from outside), pod disruption budgets and autoscaling, network policies per connection, read-only containers without privileges, and jobs for learning and evaluation.

## Release order

1. The database migrations run when the new API starts. During the update from a version before 0.2.0, uploads of knowledge documents through the old copies fail until those are gone; everything else goes on.
2. After that update, run `python -m app.knowledge_upgrade` once (`jobs.knowledgeUpgrade.enabled` in the chart). It gives existing search points their version, so that replaced texts are no longer found.
3. Going back to a version before 0.2.0 needs a database backup from before the update, because the old version cannot write to the new document table.

## Cloud

Terraform for EKS, AKS and GKE is in [deploy/terraform](../deploy/terraform/), checked with `fmt` and `validate`. It has never been applied. The [cloud deployment guide](07-cloud-deployment.md) has the steps.

[Back to the project](../README.md)
