#!/bin/sh
# Author: Animesh Kumar Dubey
# Creates every topic up front, because the broker doesn't create topics by itself. Safe to run again.
# With KAFKA_ADMIN_PASSWORD set it first creates a login for each service that may use its own topics only.
set -e
broker() { rpk "$@" -X brokers="$BROKERS"; }
if [ -n "$KAFKA_ADMIN_PASSWORD" ]; then
  login() { rpk security user create "$1" -p "$2" --mechanism SCRAM-SHA-512 -X admin.hosts="${BROKERS%%:*}:9644"; }
  login admin "$KAFKA_ADMIN_PASSWORD"
  login exam-api "$KAFKA_EXAM_API_PASSWORD"
  login ai-risk "$KAFKA_AI_RISK_PASSWORD"
  broker() { rpk "$@" -X brokers="$BROKERS" -X user=admin -X pass="$KAFKA_ADMIN_PASSWORD" -X sasl.mechanism=SCRAM-SHA-512; }
  allow() { broker security acl create --allow-principal "User:$1" "$2" "$3" --resource-pattern-type "$4" --operation "$5"; }
  for prefix in exam. review. proctor.; do allow exam-api --topic "$prefix" prefixed write,describe; done
  allow exam-api --topic proctor.signal.generated.v1 literal read
  allow exam-api --group exam- prefixed read
  allow ai-risk --topic proctor.features.v1 literal read,describe
  allow ai-risk --topic proctor. prefixed write,describe
  allow ai-risk --group exam-ai- prefixed read
fi
for topic in \
  exam.draft.created.v1 exam.published.v1 \
  exam.attempt.started.v1 exam.answer.saved.v1 exam.attempt.submitted.v1 \
  proctor.features.v1 proctor.features.dlq.v1 \
  proctor.signal.generated.v1 proctor.signal.generated.v1.dlq \
  review.case.opened.v1 review.decision.recorded.v1 review.appeal.opened.v1 review.appeal.decided.v1
do
  broker topic describe "$topic" >/dev/null 2>&1 || broker topic create "$topic" --partitions 3
done
