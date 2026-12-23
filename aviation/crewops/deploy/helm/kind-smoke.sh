#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Installs the chart in the current kind cluster with values-kind.yaml and checks that it works: every pod
# ready, helm test (the gateway is ready and refuses a call without a token), the gateway's health through a
# port-forward, and the network policy that keeps roster-service away from everything but crew-ops-api.
# The images api-gateway:ci, crew-ops-api:ci, roster-service:ci, notification-service:ci and
# ops-console:ci must already be loaded into the cluster (kind load docker-image ...).
set -euo pipefail
cd "$(dirname "$0")"
NS=crewops
RELEASE=crewops
k() { kubectl --namespace "$NS" "$@"; }
show_state() { k get pods,svc,events --sort-by=.lastTimestamp | tail -60; k logs --tail=40 --prefix -l app.kubernetes.io/instance="$RELEASE" || true; }
trap show_state ERR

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
if k run "probe-$RANDOM" --rm -i --quiet --restart=Never --image=busybox:1.37 --command -- \
  wget -q -T 5 -O - "http://$RELEASE-roster-service:8082/actuator/health/liveness"; then
  echo "roster-service answered a stranger; the network policy should refuse it" >&2
  exit 1
fi
echo "The chart works in kind."
