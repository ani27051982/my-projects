#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Installs the chart in the current cluster (kind or k3s) and proves that it works: the probes, the public
# address, the sign-in settings, a refused call without a token, a risk signal through Kafka with passwords,
# and the network policies. The images online-exam-{gateway,service,ai-risk,web}:ci must be in the cluster.
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
NS=online-exam
k() { kubectl --namespace "$NS" "$@"; }
show_state() { k get pods,events; k logs --tail=10 --prefix -l app.kubernetes.io/instance=exam; }
trap show_state ERR

helm upgrade --install eg oci://docker.io/envoyproxy/gateway-helm --version v1.10.1 \
  --namespace envoy-gateway-system --create-namespace --wait --timeout 5m
kubectl apply -f deploy/kind/envoy.yaml

kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
k create configmap mongo-init --from-file=infra/mongo/init.js --dry-run=client -o yaml | k apply -f -
k create configmap kafka-init --from-file=infra/kafka-topics.sh --dry-run=client -o yaml | k apply -f -
k apply -f deploy/kind/dependencies.yaml
k wait --for=condition=complete job/mongo-init job/kafka-init --timeout=300s
k create secret generic exam-runtime-secrets --dry-run=client -o yaml \
  --from-literal=mongodb-uri='mongodb://mongodb:27017/exam_platform?replicaSet=rs0' \
  --from-literal=kafka-bootstrap-servers=kafka:9092 \
  --from-literal=kafka-exam-password=kind-only-api --from-literal=kafka-ai-password=kind-only-ai | k apply -f -

helm upgrade --install exam deploy/helm/online-exam --namespace "$NS" -f deploy/kind/values-kind.yaml --wait --timeout 5m
helm test exam --namespace "$NS" --logs

echo "The public address leads to the gateway"
k wait --for=condition=Programmed gateway/exam --timeout=300s
envoy=$(kubectl -n envoy-gateway-system get svc -o name -l gateway.envoyproxy.io/owning-gateway-name=exam)
kubectl -n envoy-gateway-system port-forward "$envoy" 18080:80 >/dev/null &
trap "kill $!" EXIT
answer() { curl -s -o /dev/null -w '%{http_code}' --retry 20 --retry-all-errors --retry-delay 2 -H 'Host: exam.kind.test' "localhost:18080$1"; }
[ "$(answer /config.json)" = 200 ]
[ "$(answer /api/v1/exams)" = 401 ]
[ "$(answer /api/actuator/prometheus)" != 200 ]

echo "A measurement goes through Kafka and the model to MongoDB"
session='{"windows":4,"observed_seconds":240,"focus_loss_count":0,"focus_away_seconds":0,"fullscreen_exit_count":0,"paste_count":0,"network_drop_count":0,"camera_seconds":240,"face_missing_seconds":0,"multiple_faces_seconds":160,"gaze_away_seconds":60,"low_light_seconds":0,"microphone_seconds":240,"voice_seconds":180,"typing_seconds":0,"typing_rhythm_shift":0}'
echo '{"event_id":"kind-1","tenant_id":"kind","schema_version":1,"payload":{"attempt_id":"kind-attempt","active_signals":["browser","camera","microphone"],"session":'"$session"'}}' \
  | k exec -i deploy/kafka -- rpk topic produce proctor.features.v1 -X user=admin -X pass=kind-only-admin -X sasl.mechanism=SCRAM-SHA-512
for _ in $(seq 1 30); do
  signal=$(k exec deploy/mongodb -- mongosh --quiet exam_platform --eval 'const s = db.risk_signals.findOne({source_event_id: "kind-1"}); print(s ? s.event.payload.score : "")')
  [ -n "$signal" ] && break
  sleep 1
done
[ -n "$signal" ] || { echo "no risk signal was stored" >&2; show_state; exit 1; }
echo "score: $signal"

echo "Another pod reaches the gateway, but no service behind it"
probe() { k run "probe-$RANDOM" --rm -i --quiet --restart=Never --image=online-exam-web:ci --image-pull-policy=Never --command -- wget -q -T 5 -O - "$1"; }
probe http://exam-gateway/config.json
for closed in http://exam-web/config.json http://exam-exam:8080/actuator/health/liveness http://exam-ai:8081/health/live; do
  if probe "$closed"; then echo "$closed answered, but the network policy should refuse it" >&2; exit 1; fi
done
echo "The chart works."
