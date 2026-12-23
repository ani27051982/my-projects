#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
#
# Installs the whole chart into an existing kind cluster, waits for every pod, and runs an
# investigation in it. Assumes the cluster exists (kind create cluster) and that the images
# commerce-gateway, commerce-api, commerce-agents and commerce-console, all with the tag "ci",
# were loaded with `kind load docker-image`.
#
# Environment:
#   NAMESPACE      namespace to install into        (default: commerce-ci)
#   RELEASE        Helm release name                (default: commerce-platform)
#   KUBE_CONTEXT   kubectl/helm context             (default: kind-kind)
#   TIMEOUT        rollout timeout                  (default: 300s)
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
CHART_DIR="${DEPLOY_DIR}/helm/commerce-platform"

NAMESPACE="${NAMESPACE:-commerce-ci}"
RELEASE="${RELEASE:-commerce-platform}"
KUBE_CONTEXT="${KUBE_CONTEXT:-kind-kind}"
TIMEOUT="${TIMEOUT:-300s}"

# Object names follow the chart's fullname rule: the release name alone when it contains the
# chart name, otherwise "<release>-commerce-platform".
if [[ "${RELEASE}" == *commerce-platform* ]]; then
  FULLNAME="${RELEASE}"
else
  FULLNAME="${RELEASE}-commerce-platform"
fi
REALM="${DEPLOY_DIR}/../infra/keycloak/commerce-realm.json"
NEIGHBOURS=(postgres redis qdrant kafka keycloak)
PARTS=(reference-model ai-gateway agent-service api-java investigation-worker drift-monitor frontend gateway)

kc() { kubectl --context "${KUBE_CONTEXT}" -n "${NAMESPACE}" "$@"; }

log() { printf '\n==> %s\n' "$*"; }

dump_diagnostics() {
  log "Diagnostics (namespace ${NAMESPACE})"
  kc get pods -o wide || true
  kc get events --sort-by=.lastTimestamp | tail -n 40 || true
  for part in "${NEIGHBOURS[@]}" "${PARTS[@]/#/${FULLNAME}-}"; do
    log "deploy/${part}"
    kc describe "deploy/${part}" | tail -n 30 || true
    kc logs "deploy/${part}" --all-containers --tail=60 || true
  done
}

on_error() {
  local exit_code=$?
  echo "ci-install.sh failed (exit ${exit_code})" >&2
  dump_diagnostics
  exit "${exit_code}"
}
trap on_error ERR

for tool in kubectl helm python3; do
  command -v "${tool}" >/dev/null || { echo "${tool} is required" >&2; exit 1; }
done

log "Namespace ${NAMESPACE}"
kubectl --context "${KUBE_CONTEXT}" create namespace "${NAMESPACE}" --dry-run=client -o yaml \
  | kubectl --context "${KUBE_CONTEXT}" apply -f -

log "Neighbours: ${NEIGHBOURS[*]}"
kc create configmap commerce-realm --from-file="${REALM}" --dry-run=client -o yaml | kc apply -f -
kc apply -f "${SCRIPT_DIR}/neighbours.yaml"
for name in "${NEIGHBOURS[@]}"; do
  kc rollout status "deploy/${name}" --timeout="${TIMEOUT}"
done

log "Helm install ${RELEASE}"
helm lint "${CHART_DIR}" -f "${SCRIPT_DIR}/values-kind.yaml"
helm upgrade --install "${RELEASE}" "${CHART_DIR}" \
  --kube-context "${KUBE_CONTEXT}" \
  --namespace "${NAMESPACE}" \
  -f "${SCRIPT_DIR}/values-kind.yaml"

log "Rollouts"
for part in "${PARTS[@]}"; do
  kc rollout status "deploy/${FULLNAME}-${part}" --timeout="${TIMEOUT}"
done
kc get pods -o wide

log "One investigation, from outside"
kc port-forward "svc/${FULLNAME}-gateway" 3000:8088 >/dev/null &
forwards=($!)
kc port-forward svc/keycloak 8081:8080 >/dev/null &
forwards+=($!)
trap 'kill "${forwards[@]}" 2>/dev/null || true' EXIT
python3 "${SCRIPT_DIR}/check_cluster.py"
log "OK"
