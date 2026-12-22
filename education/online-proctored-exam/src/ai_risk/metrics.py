"""Prometheus metrics of the service. Author: Animesh Kumar Dubey."""

from prometheus_client import Counter, Gauge, Histogram

SIGNALS = Counter(
    "ai_risk_signals_total",
    "Signals produced, by whether they ask for a human review",
    ["requires_human_review", "model_kind", "source"],
)
SCORING_SECONDS = Histogram(
    "ai_risk_scoring_seconds",
    "Time to turn one session into a signal",
    buckets=(0.0001, 0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.05, 0.25),
)
WORKER_RUNNING = Gauge("ai_risk_worker_running", "1 while the Kafka worker is connected")
WORKER_RESTARTS = Counter("ai_risk_worker_restarts_total", "Times the Kafka worker started over")
RETRIES = Counter("ai_risk_retries_total", "Retries after a MongoDB or Kafka failure")
UNREADABLE = Counter(
    "ai_risk_dlq_messages_total", "Messages sent to the dead letter topic", ["error_type"]
)
