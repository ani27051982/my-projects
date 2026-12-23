<!-- Author: Animesh Kumar Dubey -->

# Technology choices

| Choice | Why |
|---|---|
| Spring Cloud Gateway on WebFlux | One entry for merchants and operators: caller checks, limits in Redis, time limits and breakers, in the same language as the payout API |
| DBOS Transact | Durable workflows as a library on the PostgreSQL that is already there, so the saga survives a crash without another server to run |
| Resilience4j | Breakers and bulkheads for each partner, the route policy, Keycloak and each webhook receiver |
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
| ClickHouse | Reads months of decisions and spreads in seconds for the weekly report and the Parquet training sets, without loading the payout database |
| Kafka | Carries attempt outcomes to the health worker and payout events to anything downstream |
| Keycloak | Signs in operators, merchants that prefer a client login to an API key, and the payout API itself when it calls the route policy |
| OpenTelemetry, Prometheus, Loki, Jaeger, Grafana, Alertmanager | Traces, metrics and logs across Java and Python in one place, and mails when something needs a person |
| k6 and Toxiproxy | Load tests, and failure tests that cut or silence one connection at a time |
| Syft and Grype | List what is inside each image and compare it with known weaknesses |
| Helm and Terraform | One chart for every cluster, and Terraform for the managed services on AWS, Azure and Google Cloud |
| Docker Compose and GitHub Actions | One command runs the platform locally; CI runs every test suite with 99% coverage gates, the security scan, the Helm and Terraform checks and an end-to-end check |

## Newer patterns in use

- **Durable execution** instead of a hand-written saga table and recovery job.
- **Gateway API** instead of Ingress in the Helm chart. The Ingress NGINX project has been retired, and Envoy Gateway and every large cloud support the new API.
- **Breakers that share a view:** partner health travels through Feast, so one replica's bad experience protects the others.

[Back to the project](../README.md)
