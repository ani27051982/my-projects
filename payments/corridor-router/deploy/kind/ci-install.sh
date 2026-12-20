#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
#
# Installs the corridor-router chart into an existing kind cluster, waits for every deployment
# and sends one payout through the payout API. Assumes `kind create cluster` ran and that the
# images corridor-payout-api:ci, corridor-route-policy:ci and corridor-feature-server:ci are loaded.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHART_DIR="${SCRIPT_DIR}/../helm/corridor-router"
NAMESPACE="${NAMESPACE:-corridor-ci}"
RELEASE="${RELEASE:-corridor-router}"
KUBE_CONTEXT="${KUBE_CONTEXT:-kind-kind}"
TIMEOUT="${TIMEOUT:-420s}"

kc() { kubectl --context "${KUBE_CONTEXT}" -n "${NAMESPACE}" "$@"; }
log() { printf '\n==> %s\n' "$*"; }

on_error() {
  local code=$?
  log "Diagnostics"
  kc get pods -o wide || true
  kc get events --sort-by=.lastTimestamp | tail -n 40 || true
  for d in $(kc get deploy -o name 2>/dev/null); do
    log "logs ${d}"
    kc logs "${d}" --all-containers --tail=150 || true
  done
  exit "${code}"
}
trap on_error ERR

log "Namespace and dependencies"
kubectl --context "${KUBE_CONTEXT}" create namespace "${NAMESPACE}" --dry-run=client -o yaml \
  | kubectl --context "${KUBE_CONTEXT}" apply -f -
kc apply -f "${SCRIPT_DIR}/dependencies.yaml"
kc rollout status deploy/postgres --timeout="${TIMEOUT}"
kc rollout status deploy/redis --timeout="${TIMEOUT}"

log "Install the chart"
helm --kube-context "${KUBE_CONTEXT}" upgrade --install "${RELEASE}" "${CHART_DIR}" \
  --namespace "${NAMESPACE}" -f "${SCRIPT_DIR}/values-kind.yaml" --wait --timeout "${TIMEOUT}"

for d in payout-api route-policy feature-server; do
  kc rollout status "deploy/${RELEASE}-${d}" --timeout="${TIMEOUT}"
done
kc get networkpolicy

log "Send a payout through the payout API"
kc port-forward "svc/${RELEASE}-payout-api" 18080:8080 >/tmp/pf.log 2>&1 &
PF=$!
trap 'kill ${PF} 2>/dev/null || true' EXIT
for i in $(seq 1 30); do
  curl -fs localhost:18080/actuator/health/readiness >/dev/null && break
  sleep 2
done
status=$(curl -s -o /tmp/payout.json -w '%{http_code}' -X POST localhost:18080/api/v1/payouts \
  -H 'X-Api-Key: kind-key' -H 'Idempotency-Key: kind-ci-0001' -H 'Content-Type: application/json' \
  -d '{"amount":1500,"sourceCurrency":"INR","targetCurrency":"EUR","purpose":"FAMILY","beneficiaryName":"Asha Rao","beneficiaryAccount":"DE89370400440532013000"}')
cat /tmp/payout.json; echo
[ "${status}" = "201" ]
grep -q '"policyVersion":"bandit-' /tmp/payout.json
log "Chart installed and a payout was routed by the bandit"
