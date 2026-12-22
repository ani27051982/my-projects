#!/bin/sh
# Author: Animesh Kumar Dubey
# Creates every topic up front, because the broker doesn't create topics by itself. Safe to run again.
set -e
for topic in \
  exam.draft.created.v1 exam.published.v1 \
  exam.attempt.started.v1 exam.answer.saved.v1 exam.attempt.submitted.v1 \
  proctor.features.v1 proctor.features.dlq.v1 \
  proctor.signal.generated.v1 proctor.signal.generated.v1.dlq \
  review.case.opened.v1 review.decision.recorded.v1 review.appeal.opened.v1 review.appeal.decided.v1
do
  rpk topic describe "$topic" -X brokers="$BROKERS" >/dev/null 2>&1 \
    || rpk topic create "$topic" --partitions 3 -X brokers="$BROKERS"
done
