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
| Docker Compose and GitHub Actions | One command runs the stack locally; CI runs both test suites with 90% coverage gates and an end-to-end check |

## Choices left for later

ONNX Runtime serving, Ray for distributed training, MLflow for the model registry, Kafka and Feast for features, and Keycloak for identities are in the [target design](architecture/target-hld.png). The NumPy serving path already keeps the inference contract small enough to swap to ONNX without changing the API.

[Back to the project](../README.md)
