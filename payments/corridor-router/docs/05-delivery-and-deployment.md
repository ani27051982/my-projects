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
| End-to-end check | The Docker Compose stack: trained bandit served, replay, cascade, compliance, health and the kill switch |

## CI

The [workflow](../../../.github/workflows/corridor-router.yml) runs only when this project changes. It formats and lints Python, runs both suites with a 90% line-coverage gate, publishes the coverage badges, builds both images and runs the end-to-end check against Docker Compose.

## Model release

1. Run `python -m app.train` on CPU. It writes `models/policy.npz` and `models/report.json` and exits with an error if the model fails the gate.
2. Review the report: the doubly robust lower bound must beat the logging policy and the static rule.
3. Commit both files; the image bakes them in. The kill switch returns routing to the rule at once if live results disappoint.

## Production notes

Merchant API keys belong in a secret store, not in configuration. Real partners need mTLS and signed messages. The vLLM server needs one GPU with about 8 GB of memory for the AWQ model.

[Back to the project](../README.md)
