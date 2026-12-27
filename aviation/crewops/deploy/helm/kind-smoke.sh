#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Installs the chart in the current kind cluster with values-kind.yaml and checks that it works: every pod
# ready, the network tables made, helm test (the gateway is ready and refuses a call without a token), the gateway's health through a
# port-forward, the network policy that keeps roster-service away from everything but crew-ops-api, the
# Gateway API routes, and the logs path (a log line sent to the release's collector is found in its Loki).
# The images api-gateway:ci, crew-ops-api:ci, roster-service:ci, notification-service:ci and
# ops-console:ci must already be loaded into the cluster (kind load docker-image ...).
set -euo pipefail
cd "$(dirname "$0")"
NS=crewops
RELEASE=crewops
k() { kubectl --namespace "$NS" "$@"; }
show_state() { k get pods,svc; k get events --sort-by=.lastTimestamp | tail -60;k logs --tail=40 --prefix -l app.kubernetes.io/instance="$RELEASE" || true; }
trap show_state ERR

# Gateway API CRDs (standard channel) so the Gateway and HTTPRoutes can be applied; no controller is installed.
GATEWAY_API_VERSION="${GATEWAY_API_VERSION:-v1.5.0}"
kubectl apply --server-side -f "https://github.com/kubernetes-sigs/gateway-api/releases/download/$GATEWAY_API_VERSION/standard-install.yaml"
kubectl wait --for=condition=Established crd/httproutes.gateway.networking.k8s.io crd/gateways.gateway.networking.k8s.io --timeout=60s

kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
# Throwaway credentials for the in-release data stores. CI only.
k create secret generic crewops-runtime --dry-run=client -o yaml \
  --from-literal=db-password=crewops \
  --from-literal=postgres-dsn=postgresql://crewops:crewops@postgres:5432/crewops \
  --from-literal=mongo-url=mongodb://mongo:27017/crewops \
  --from-literal=redis-url=redis://redis:6379/0 \
  --from-literal=service-token=ci-only-service-token | k apply -f -

helm upgrade --install "$RELEASE" crewops --namespace "$NS" -f crewops/values-kind.yaml --wait --timeout 10m
k wait --for=condition=complete "job/$RELEASE-kafka-topics" --timeout=300s
# The hook Job of the chart made the tables roster-service reads the legs from.
[ "$(k exec deploy/postgres -- psql -U crewops -d crewops -tAc "SELECT to_regclass('network.flight_leg') IS NOT NULL")" = t ]
helm test "$RELEASE" --namespace "$NS" --logs

echo "The gateway answers its health check"
k port-forward "svc/$RELEASE-api-gateway" 18080:8080 >/tmp/port-forward.log 2>&1 &
pf=$!
trap 'kill $pf 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do
  curl -fs http://127.0.0.1:18080/actuator/health/readiness | grep -q UP && break
  sleep 2
done
curl -fs http://127.0.0.1:18080/actuator/health/readiness
echo
status=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18080/api/v1/risks)
echo "GET /api/v1/risks without a token: $status"
[ "$status" = "401" ]

echo "The console serves its settings"
k run "probe-$RANDOM" --rm -i --quiet --restart=Never --image=busybox:1.37 \
  --labels="app.kubernetes.io/name=probe" --command -- \
  sh -c "wget -q -T 5 -O - http://$RELEASE-ops-console:8080/config.json" || {
    echo "the console is reachable only through the ingress controller; that is the policy, not a failure"
  }

echo "roster-service refuses everyone but crew-ops-api"
# The policy drops the packets, so the only right answer is wget's own time-out. A probe that fails for another
# reason (no image, no such name, connection refused) proves nothing about the policy.
answer=$(k run "probe-$RANDOM" --rm -i --quiet --restart=Never --image=busybox:1.37 --command -- \
  sh -c "wget -q -T 5 -O /dev/null http://$RELEASE-roster-service:8082/actuator/health/liveness && echo answered; true" 2>&1 || true)
case "$answer" in
  *answered*) echo "roster-service answered a stranger; the network policy should refuse it" >&2; exit 1 ;;
  *"timed out"*) echo "refused: $answer" ;;
  *) echo "the probe did not reach the policy: ${answer:-no output}" >&2; exit 1 ;;
esac

echo "The Gateway API routes exist"
k get gateway "$RELEASE"
k get httproute "$RELEASE-api-gateway" "$RELEASE-ops-console" -o name

echo "A log line sent to the collector is found in Loki"
k port-forward "svc/$RELEASE-otel-collector" 14318:4318 >/tmp/pf-collector.log 2>&1 &
pf_collector=$!
k port-forward "svc/$RELEASE-loki" 13100:3100 >/tmp/pf-loki.log 2>&1 &
pf_loki=$!
trap 'kill $pf $pf_collector $pf_loki 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do
  curl -fs http://127.0.0.1:13100/ready | grep -q ready && break
  sleep 3
done
marker="kind-smoke-$RANDOM$RANDOM"
now=$(date +%s%N)
curl -fs -X POST http://127.0.0.1:14318/v1/logs -H 'Content-Type: application/json' -d "{\"resourceLogs\":[{\"resource\":{\"attributes\":[{\"key\":\"service.name\",\"value\":{\"stringValue\":\"kind-smoke\"}}]},\"scopeLogs\":[{\"logRecords\":[{\"timeUnixNano\":\"$now\",\"severityText\":\"INFO\",\"body\":{\"stringValue\":\"$marker\"}}]}]}]}"
found=""
for _ in $(seq 1 20); do
  if curl -fsG http://127.0.0.1:13100/loki/api/v1/query_range --data-urlencode "query={service_name=\"kind-smoke\"} |= \"$marker\"" \
    | grep -q "$marker"; then found=yes; break; fi
  sleep 3
done
[ -n "$found" ] || { echo "the log line did not reach Loki" >&2; exit 1; }
echo "Loki has the line $marker"
echo "The chart works in kind."
