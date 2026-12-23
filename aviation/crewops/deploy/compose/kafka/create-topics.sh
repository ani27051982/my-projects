#!/bin/sh
# Author: Animesh Kumar Dubey
# One topic per JSON Schema in contracts/events (topic name = file name), each with a .dlq twin.
# Seven days' retention, as in the design. Topics that exist are left alone.
set -eu
BROKERS="${BROKERS:-redpanda:9092}"
PARTITIONS="${PARTITIONS:-3}"
REPLICAS="${REPLICAS:-1}"
RETENTION_MS="${RETENTION_MS:-604800000}"

existing="$(rpk topic list --brokers "$BROKERS" --format json 2>/dev/null || true)"
for schema in /contracts/events/*.json; do
  topic="$(basename "$schema" .json)"
  for name in "$topic" "$topic.dlq"; do
    if printf '%s' "$existing" | grep -q "\"$name\""; then
      echo "exists: $name"
      continue
    fi
    rpk topic create "$name" --brokers "$BROKERS" -p "$PARTITIONS" -r "$REPLICAS" -c "retention.ms=$RETENTION_MS"
  done
done
rpk topic list --brokers "$BROKERS"

# Consumer lag per group on /public_metrics (redpanda_kafka_consumer_group_lag_max), for the KafkaConsumerLagHigh
# alert. Redpanda v24.3 does not know this setting yet; the alert then computes lag from the committed offsets.
rpk cluster config set enable_consumer_group_metrics '["group", "partition", "consumer_lag"]' \
  -X admin.hosts="${ADMIN_HOSTS:-redpanda:9644}" || echo "consumer group lag metric not available in this Redpanda; the alert uses the committed offsets instead"
