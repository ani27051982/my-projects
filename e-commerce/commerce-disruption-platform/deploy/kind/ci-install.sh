#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
#
# Installs the commerce-platform chart into an existing kind cluster and checks that the API
# reports ready. Assumes the cluster exists (kind create cluster) and that the images
# commerce-api:ci and commerce-console:ci were loaded with `kind load docker-image`.
#
# Environment:
#   NAMESPACE      namespace to install into        (default: commerce-ci)
#   RELEASE        Helm release name                (default: commerce-platform)
#   KUBE_CONTEXT   kubectl/helm context             (default: kind-kind)
#   TIMEOUT        rollout timeout                  (default: 300s)
set -euo pipefail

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
API_DEPLOY="${FULLNAME}-api-java"
FRONTEND_DEPLOY="${FULLNAME}-frontend"

kc() { kubectl --context "${KUBE_CONTEXT}" -n "${NAMESPACE}" "$@"; }

log() { printf '\n==> %s\n' "$*"; }

dump_diagnostics() {
  log "Diagnostics (namespace ${NAMESPACE})"
  kc get pods -o wide || true
  kc get events --sort-by=.lastTimestamp | tail -n 40 || true
  for deploy in postgres "${API_DEPLOY}" "${FRONTEND_DEPLOY}"; do
    log "describe deploy/${deploy}"
    kc describe "deploy/${deploy}" || true
    log "logs deploy/${deploy}"
    kc logs "deploy/${deploy}" --all-containers --tail=200 || true
    kc logs "deploy/${deploy}" --all-containers --previous --tail=100 2>/dev/null || true
  done
}

on_error() {
  local exit_code=$?
  echo "ci-install.sh failed (exit ${exit_code})" >&2
  dump_diagnostics
  exit "${exit_code}"
}
trap on_error ERR

for tool in kubectl helm; do
  command -v "${tool}" >/dev/null || { echo "${tool} is required" >&2; exit 1; }
done

log "Namespace ${NAMESPACE}"
kubectl --context "${KUBE_CONTEXT}" create namespace "${NAMESPACE}" --dry-run=client -o yaml \
  | kubectl --context "${KUBE_CONTEXT}" apply -f -

log "Postgres"
kc apply -f "${SCRIPT_DIR}/postgres.yaml"
kc rollout status deploy/postgres --timeout="${TIMEOUT}"

log "Helm install ${RELEASE}"
helm lint "${CHART_DIR}" -f "${SCRIPT_DIR}/values-kind.yaml"
helm upgrade --install "${RELEASE}" "${CHART_DIR}" \
  --kube-context "${KUBE_CONTEXT}" \
  --namespace "${NAMESPACE}" \
  -f "${SCRIPT_DIR}/values-kind.yaml" \
  --wait=false

log "Rollouts"
kc rollout status "deploy/${API_DEPLOY}" --timeout="${TIMEOUT}"
kc rollout status "deploy/${FRONTEND_DEPLOY}" --timeout="${TIMEOUT}"

log "Readiness check through the api-java Service"
url="http://${API_DEPLOY}:8080/actuator/health/readiness"
body=""
for attempt in 1 2 3 4 5; do
  pod="readiness-check-${attempt}-$RANDOM"
  if body="$(kc run "${pod}" --rm -i --quiet --restart=Never \
      --image=curlimages/curl:8.11.1 --command -- \
      curl -fsS --max-time 10 "${url}" 2>&1)"; then
    if grep -q '"status":"UP"' <<<"${body}"; then
      echo "api-java readiness: ${body}"
      kc get pods -o wide
      log "OK"
      exit 0
    fi
  fi
  echo "attempt ${attempt}: not UP yet: ${body}"
  sleep 5
done

echo "api-java never reported UP at ${url}" >&2
dump_diagnostics
exit 1
