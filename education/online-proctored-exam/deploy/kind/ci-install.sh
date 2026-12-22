#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Installs the chart in the current cluster (kind or k3s) and proves that it works: the probes, the sign-in
# settings, a refused call without a token, a risk signal through Kafka, and the network policies.
# The images online-exam-service:ci, online-exam-ai-risk:ci and online-exam-web:ci must be in the cluster.
set -euo pipefail
cd "$(dirname "$0")/../.."
NS=online-exam
k() { kubectl --namespace "$NS" "$@"; }
show_state() { k get pods,events; k logs --tail=10 --prefix -l app.kubernetes.io/instance=exam; }
trap show_state ERR

kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
k create configmap mongo-init --from-file=infra/mongo/init.js --dry-run=client -o yaml | k apply -f -
k create configmap kafka-init --from-file=infra/kafka-topics.sh --dry-run=client -o yaml | k apply -f -
k apply -f deploy/kind/dependencies.yaml
k wait --for=condition=complete job/mongo-init job/kafka-init --timeout=300s
k create secret generic exam-runtime-secrets --dry-run=client -o yaml \
  --from-literal=mongodb-uri='mongodb://mongodb:27017/exam_platform?replicaSet=rs0' \
  --from-literal=kafka-bootstrap-servers=kafka:9092 | k apply -f -

helm upgrade --install exam deploy/helm/online-exam --namespace "$NS" -f deploy/kind/values-kind.yaml --wait --timeout 5m
helm test exam --namespace "$NS" --logs

echo "A measurement goes through Kafka and the model to MongoDB"
session='{"windows":4,"observed_seconds":240,"focus_loss_count":0,"focus_away_seconds":0,"fullscreen_exit_count":0,"paste_count":0,"network_drop_count":0,"camera_seconds":240,"face_missing_seconds":0,"multiple_faces_seconds":160,"gaze_away_seconds":60,"low_light_seconds":0,"microphone_seconds":240,"voice_seconds":180,"typing_seconds":0,"typing_rhythm_shift":0}'
echo '{"event_id":"kind-1","tenant_id":"kind","schema_version":1,"payload":{"attempt_id":"kind-attempt","active_signals":["browser","camera","microphone"],"session":'"$session"'}}' \
  | k exec -i deploy/kafka -- rpk topic produce proctor.features.v1
for _ in $(seq 1 30); do
  signal=$(k exec deploy/mongodb -- mongosh --quiet exam_platform --eval 'const s = db.risk_signals.findOne({source_event_id: "kind-1"}); print(s ? s.event.payload.score : "")')
  [ -n "$signal" ] && break
  sleep 1
done
[ -n "$signal" ] || { echo "no risk signal was stored" >&2; show_state; exit 1; }
echo "score: $signal"

echo "Another pod reaches the web app, but neither the exam service nor the AI service"
probe() { k run "probe-$RANDOM" --rm -i --quiet --restart=Never --image=online-exam-web:ci --image-pull-policy=Never --command -- wget -q -T 5 -O - "$1"; }
probe http://exam-web/config.json
for closed in http://exam-exam:8080/actuator/health/liveness http://exam-ai:8081/health/live; do
  if probe "$closed"; then echo "$closed answered, but the network policy should refuse it" >&2; exit 1; fi
done
echo "The chart works."
