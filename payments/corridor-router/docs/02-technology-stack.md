<!-- Author: Animesh Kumar Dubey -->

# Technology choices

| Choice | Why |
|---|---|
| Java 21 and Spring Boot 4.2 | The service that moves money owns idempotency, transactions and the audit trail; Spring Data JPA, Flyway and Bean Validation cover these well |
| PostgreSQL | Payouts, decisions and attempts need transactions and a unique merchant and idempotency-key constraint |
| Python 3.12 and FastAPI | The routing decision lives next to the ML code, behind a small typed HTTP API |
| PyTorch | Trains the three heads (success, cost, settlement time) on logged traffic |
| NumPy for serving | The trained weights are exported to a `.npz` file and the forward pass and Thompson sampling run in NumPy, so the serving image has no PyTorch and starts quickly |
| Neural-linear Thompson sampling | Keeps the representation power of a network but gives calibrated uncertainty from a closed-form Bayesian linear posterior, which is cheap to sample |
| IPS, SNIPS, doubly robust | Standard off-policy estimators; doubly robust is the gate because it stays accurate when either the propensities or the reward model is imperfect |
| EWMA and CUSUM | Simple, explainable change detection on per-route failure rates |
| vLLM with Qwen2.5 7B AWQ | An OpenAI-compatible server with JSON-schema output maps free-text partner rejections to ISO 20022 codes; it is optional and the rules normaliser is the fallback |
| ISO 20022 pacs.008 | The message most payout partners accept for customer credit transfers |
| ONNX Runtime | Serves the network in the route policy; the graph is built from the trained weights, so it matches NumPy exactly |
| scikit-learn | Gradient boosting with quantile loss forecasts the FX spread (p50 and p90); isotonic regression calibrates the success probability |
| Hugging Face transformers | all-MiniLM-L6-v2 sentence embeddings map rejection messages to ISO codes on a CPU, with a confidence that feeds the review queue |
| MLflow | Tracks every training run and keeps the registry; aliases `candidate` and `champion` carry the promotion decision |
| Ray Tune | Searches hyperparameters, scored by the same doubly robust lower bound as the promotion gate |
| Feast on Redis | Shares route health between route policy replicas with sub-millisecond reads |
| Kafka | Carries attempt outcomes to the health worker and payout events to anything downstream |
| Keycloak | OIDC sign-in for operators; the operator API needs the `operator` realm role |
| OpenTelemetry, Prometheus, Grafana, Jaeger | Traces across Java and Python, metrics and the routing dashboard |
| Helm and Terraform | One chart for every cluster, and Terraform for the managed services on AWS, Azure and Google Cloud |
| Docker Compose and GitHub Actions | One command runs the platform locally; CI runs every test suite with 90% coverage gates, the Helm and Terraform checks and an end-to-end check |

## Choices left for later

Real partner connectors (mTLS, HSM signing), ClickHouse analytics and a KubeRay cluster for large searches remain in the [target design](architecture/target-hld.png).

[Back to the project](../README.md)
