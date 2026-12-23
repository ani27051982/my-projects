#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
#
# Installs the corridor-router chart into an existing kind cluster, waits for every deployment
# and sends a payout from outside: Envoy Gateway, our API gateway, the payout API. Assumes
# `kind create cluster` ran and that the images corridor-gateway:ci, corridor-payout-api:ci,
# corridor-route-policy:ci and corridor-feature-server:ci are loaded.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHART_DIR="${SCRIPT_DIR}/../helm/corridor-router"
NAMESPACE="${NAMESPACE:-corridor-ci}"
RELEASE="${RELEASE:-corridor-router}"
KUBE_CONTEXT="${KUBE_CONTEXT:-kind-kind}"
TIMEOUT="${TIMEOUT:-420s}"
ENVOY_GATEWAY_VERSION="${ENVOY_GATEWAY_VERSION:-v1.10.1}"

kc() { kubectl --context "${KUBE_CONTEXT}" -n "${NAMESPACE}" "$@"; }
log() { printf '\n==> %s\n' "$*"; }

on_error() {
  local code=$?
  log "Diagnostics"
  kc get pods -o wide || true
  kc get gateway,httproute -o yaml || true
  kc get events --sort-by=.lastTimestamp | tail -n 40 || true
  for d in $(kc get deploy,statefulset -o name 2>/dev/null); do
    log "logs ${d}"
    kc logs "${d}" --all-containers --tail=150 || true
  done
  exit "${code}"
}
trap on_error ERR

log "Envoy Gateway"
helm --kube-context "${KUBE_CONTEXT}" upgrade --install eg oci://docker.io/envoyproxy/gateway-helm \
  --version "${ENVOY_GATEWAY_VERSION}" --namespace envoy-gateway-system --create-namespace \
  --wait --timeout "${TIMEOUT}"
kubectl --context "${KUBE_CONTEXT}" apply -f "${SCRIPT_DIR}/envoy.yaml"

log "Namespace and dependencies"
kubectl --context "${KUBE_CONTEXT}" create namespace "${NAMESPACE}" --dry-run=client -o yaml \
  | kubectl --context "${KUBE_CONTEXT}" apply -f -
kc create configmap corridor-realm --dry-run=client -o yaml \
  --from-file="${SCRIPT_DIR}/../../infra/keycloak/corridor-realm.json" | kc apply -f -
kc apply -f "${SCRIPT_DIR}/dependencies.yaml"
kc rollout status deploy/postgres --timeout="${TIMEOUT}"
kc rollout status deploy/redis --timeout="${TIMEOUT}"
kc rollout status deploy/keycloak --timeout="${TIMEOUT}"

log "Install the chart"
helm --kube-context "${KUBE_CONTEXT}" upgrade --install "${RELEASE}" "${CHART_DIR}" \
  --namespace "${NAMESPACE}" -f "${SCRIPT_DIR}/values-kind.yaml" --wait --timeout "${TIMEOUT}"

for d in deploy/gateway statefulset/payout-api deploy/route-policy deploy/feature-server; do
  kc rollout status "${d%%/*}/${RELEASE}-${d##*/}" --timeout="${TIMEOUT}"
done
kc get networkpolicy
kc wait --for=condition=Programmed "gateway/${RELEASE}" --timeout="${TIMEOUT}"

log "Send a payout from outside"
ENVOY=$(kubectl --context "${KUBE_CONTEXT}" -n envoy-gateway-system get svc -o name \
  -l "gateway.envoyproxy.io/owning-gateway-name=${RELEASE}")
kubectl --context "${KUBE_CONTEXT}" -n envoy-gateway-system port-forward "${ENVOY}" 18080:80 >/tmp/pf.log 2>&1 &
PF=$!
trap 'kill ${PF} 2>/dev/null || true' EXIT
send() {
  curl -s -o /tmp/payout.json -w '%{http_code}' -X POST localhost:18080/api/v1/payouts \
    -H 'Host: payouts.kind.test' -H 'X-Api-Key: kind-key' -H "Idempotency-Key: kind-ci-0001" \
    -H 'Content-Type: application/json' \
    -d '{"amount":1500,"sourceCurrency":"INR","targetCurrency":"EUR","purpose":"FAMILY","beneficiaryName":"Asha Rao","beneficiaryAccount":"DE89370400440532013000"}'
}
status=000
for _ in $(seq 1 30); do
  status=$(send) || true
  [[ "${status}" =~ ^20 ]] && break
  sleep 2
done
cat /tmp/payout.json; echo
[[ "${status}" =~ ^20[01]$ ]]
grep -q '"policyVersion":"bandit-' /tmp/payout.json

log "What must not work"
code() { curl -s -o /dev/null -w '%{http_code}' -H 'Host: payouts.kind.test' "$@"; }
[ "$(code localhost:18080/actuator/health)" = 404 ]
[ "$(code localhost:18080/api/v1/routes)" = 401 ]
# A pod that is not ours may not reach the payout API directly (needs a CNI that enforces policies).
if kc run intruder --rm -i --restart=Never --image=busybox:1.37 --timeout=60s -- \
     wget -qO- -T 5 "http://${RELEASE}-payout-api:8080/actuator/health"; then
  echo "network policies do not protect the payout API"; exit 1
fi

log "A restarted replica keeps its name"
kc delete pod "${RELEASE}-payout-api-0" --wait
kc rollout status "statefulset/${RELEASE}-payout-api" --timeout="${TIMEOUT}"
[[ "$(send)" = 200 ]]
log "Chart installed; a payout came in from outside and was routed by the bandit"
