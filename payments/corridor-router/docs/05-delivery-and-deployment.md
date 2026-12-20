<!-- Author: Animesh Kumar Dubey -->

# Development, testing and deployment

## Local development

```bash
# Python
cd services/route-policy
python -m pip install -r requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
ruff format --check app tests && ruff check app tests && pytest

# Java (needs JDK 21; tests start an embedded PostgreSQL)
cd services/payout-api-java
mvn verify
```

## Tests

| Suite | What it covers |
|---|---|
| Python unit tests | Features, rewards, simulator, NumPy and PyTorch parity, propensities, training, every OPE estimator, health states, both normalisers, every endpoint |
| Java unit tests | Compliance rules, pacs.008 mapping, simulated partner, fees, policy client wire format, rule fallback, orchestrator cascade |
| Java integration test | Whole application with Flyway on embedded PostgreSQL and a stub policy server: idempotency, tenancy, API keys, validation, cascade, hard failure, policy outage |
| Hugging Face model test | Runs the real MiniLM model in CI and checks it maps four rejection messages to the right codes |
| Helm | Lint and schema checks with every values file, then a kind install that routes a payout |
| Terraform | `fmt` and `validate` for AWS, Azure and GCP, without credentials or a backend |
| End-to-end check | The whole Compose platform: ONNX bandit, replay, signed webhook, cascade, compliance, Kafka to Feast, Keycloak sign-in, operator API, kill switch, Jaeger traces and Prometheus metrics |

## CI

The [workflow](../../../.github/workflows/corridor-router.yml) runs only when this project changes. It formats and lints Python, runs both suites with a 90% line-coverage gate, publishes the coverage badges, builds every image, checks the Helm chart in kind, validates the Terraform and runs the end-to-end check against Docker Compose.

## Model release

1. Run `python -m app.train --mlflow-uri <tracking uri>` (or let the nightly CronJob do it). It writes `policy.npz`, `policy.onnx`, `fx_forecaster.joblib` and `report.json`, logs them to MLflow and registers a version; a version that passes the gate gets the `candidate` alias.
2. Optionally search hyperparameters first with `python -m app.tune`.
3. Load the candidate next to the champion and run it in shadow, then as a canary, through the operator API.
4. Approve it with `python -m app.registry approve --version <n> --by <name>`; the route policy downloads the champion when it starts.
5. The kill switch returns routing to the rule at once if live results disappoint.

Without MLflow, the files in `models/` are baked into the image, as in the local stack.

## Production notes

Merchant API keys, the admin token and the webhook secret belong in the cloud's secret store, synced into the cluster. Real partners need mTLS and signed messages. The vLLM server needs one GPU with about 8 GB of memory for the AWQ model. Cloud deployment is described in the [deployment guide](07-deploy-to-the-cloud.md).

[Back to the project](../README.md)
