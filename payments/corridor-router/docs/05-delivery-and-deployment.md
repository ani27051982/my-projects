<!-- Author: Animesh Kumar Dubey -->

# Development, testing and deployment

## Local development

```bash
# Python (the integration tests start Redis, Kafka, ClickHouse and PostgreSQL in Docker)
cd services/route-policy
python -m pip install -r requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
ruff format --check app tests && ruff check app tests && pytest

# Java (needs JDK 21 and Docker), in services/payout-api-java and services/gateway-java
mvn verify
```

## Tests

| Suite | What it covers |
|---|---|
| Payout API | Compliance, pacs.008 and pacs.002, signing with PKCS#12 and a software HSM, every partner answer, breakers, the saga stopped and restarted between any two steps, outbox order and retries, migrations from the previous version, security |
| Gateway | Routes, limits, forged identity headers, breaker, bulkhead, time limits, Redis away |
| Route policy and workers | Features, rewards, model parity, propensities, every off-policy estimator, health, both normalisers, every endpoint, Kafka to Feast, ClickHouse, Parquet, the weekly mail, the Feast definitions on a real Redis |
| Partner simulator | Certificates, signatures, ledger, quotes |
| End to end | [check_stack.py](../infra/e2e/check_stack.py) on the whole platform; it also guards against regressions of the first version's behaviour |
| Load | [run.sh](../infra/load/run.sh): k6 through the gateway, then a comparison of the API, the database and the banks' ledgers |
| Failures | [run_faults.py](../infra/faults/run_faults.py): Toxiproxy cuts or silences one connection at a time |
| Chart and clouds | [check_chart.sh](../deploy/helm/check_chart.sh): schemas, and what a first install in each cloud needs; [check_cloud.py](../infra/scan/check_cloud.py): services that are still sold, a creator for every Kafka topic, pods that fit their machines. It also warns 90 days before a cloud ends the support of a Kubernetes version, and fails only on Mondays, once no new cluster can have it |
| Alert rules | [alerts_test.yml](../infra/observability/alerts_test.yml): the error alert fires during a database outage and stays quiet for a single failed call |

To run the whole-system tests yourself:

```bash
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.test.yml"
export PARTNER_STATUS_CHECKS=PT2S,PT3S,PT3S          # so that a payout is held within a minute
$COMPOSE up -d --build --wait
docker cp corridor-router-partner-simulator-1:/certs/. /tmp/certs/
python3 infra/e2e/check_stack.py --certs /tmp/certs --wait-for-held 90
bash infra/load/run.sh /tmp/certs /tmp/load
$COMPOSE -f docker-compose.faults.yml up -d --wait
python3 infra/faults/run_faults.py --certs /tmp/certs
```

### Measured results

Measured on one machine with 4 CPUs that ran the load generator and all 20 containers together:

| Load | Result |
|---|---|
| 20 payouts a second | 95% answered within 0.53 to 0.75 s, including the simulated banks' own delay |
| 60 payouts a second | 95% answered within 1.9 to 2.0 s |
| Whole run | 6,455 accepted payouts: all stored, all finished, none paid twice |

## CI

The [workflow](../../../.github/workflows/corridor-router.yml) runs when this project changes. It tests all four services with a 99% gate on lines and branches, publishes the coverage badges, scans every image, checks the Helm chart in kind, validates the Terraform, trains a small model into MLflow and runs the end-to-end check. The load and failure tests run on the main branch, and the security scan also runs every Monday. A finding may be accepted in [grype.yaml](../infra/scan/grype.yaml) only with a reason and a last day.

## Model release

1. Run `python -m app.train --mlflow-uri <tracking uri>`, with `--data <folder>` to use the exported traffic (or let the nightly CronJobs do both). It writes `policy.npz`, `policy.onnx`, `fx_forecaster.joblib` and `report.json`, logs them to MLflow and registers a version; a version that passes the gate gets the `candidate` alias.
2. Optionally search hyperparameters first with `python -m app.tune`. With `RAY_ADDRESS` set it uses the KubeRay cluster from the chart.
3. Load the candidate next to the champion and run it in shadow, then as a canary, through the operator API.
4. Approve it with `python -m app.registry approve --version <n> --by <name>`; the route policy downloads the champion when it starts.
5. The kill switch returns routing to the rule at once if live results disappoint.

Without MLflow, the files in `models/` are baked into the image, as in the local stack.

## Production notes

Merchant API keys, the service client's secret, the partner certificates and the webhook secret belong in the cloud's secret store, synced into the cluster. For a real bank, set `config.partners.mode: http` with its address, your client certificate and your signing key; use PKCS#11 when the key must stay in a hardware module. The vLLM server needs one GPU with about 8 GB of memory for the AWQ model. Cloud deployment is described in the [deployment guide](07-deploy-to-the-cloud.md).

[Back to the project](../README.md)
