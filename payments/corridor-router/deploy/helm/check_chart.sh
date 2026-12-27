#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Lints the chart, renders it with every values file, checks the objects against the Kubernetes and
# custom-resource schemas, and looks for what a first install in a cloud needs. Needs helm and kubeconform.
set -euo pipefail
cd "$(dirname "$0")"
OUT="$(mktemp)"
CRDS='https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'

fail() { echo "$values: $1"; exit 1; }

for values in corridor-router/values.yaml corridor-router/values-{aws,azure,gcp}.yaml ../kind/values-{kind,everything}.yaml; do
  echo "== $values"
  helm lint corridor-router -f "$values" >/dev/null
  helm template ci corridor-router -f "$values" > "$OUT"
  kubeconform -strict -summary -ignore-missing-schemas -kubernetes-version 1.36.0 \
    -schema-location default -schema-location "$CRDS" < "$OUT"
  case "$values" in corridor-router/values-*) ;; *) continue ;; esac
  # A new MLflow has no champion, and the pods would wait for one for ever.
  if grep -q fetch-model "$OUT"; then fail "a first install needs a model from MLflow"; fi
  # The load balancer's own check asks for / on the public port, which answers 401.
  grep -Eq '^kind: (HealthCheckPolicy|TargetGroupConfiguration)' "$OUT" && grep -Eq '[pP]ath: /readyz' "$OUT" \
    || fail "the load balancer does not ask for /readyz"
  # The API server refuses a TLS block that names no certificate. The schemas do not see that.
  [ "$(grep -c 'mode: Terminate' "$OUT")" = "$(grep -cE 'certificateRefs: \[\{kind: Secret, name: [^ }]+\}' "$OUT")" ] \
    || fail "a TLS block names no certificate"
  # An ALB takes its certificate from ACM, so a Kubernetes Secret there is one that nobody writes.
  if [[ $values == *aws* ]] && grep -q certificateRefs "$OUT"; then fail "nobody writes the Secret of the certificate"; fi
  # Google adds two addresses to X-Forwarded-For, the caller's and its own; the other two add one.
  proxies=1; if [[ $values == *gcp* ]]; then proxies=2; fi
  grep -q "TRUSTED_PROXIES, value: \"$proxies\"" "$OUT" || fail "all callers would count as the load balancer"
  # MLflow refuses host names that it does not know; it knows *.svc.cluster.local.
  grep -Eq 'http://mlflow\.[a-z]+\.svc\.cluster\.local:' "$OUT" || fail "MLflow refuses the trainer's address for it"
done

# On Google Cloud Redis has a certificate authority of its own.
values=corridor-router/values-gcp.yaml
helm template ci corridor-router -f "$values" > "$OUT"
[ "$(grep -c 'mountPath: /etc/redis-ca' "$OUT")" = 3 ] || fail "gateway, route policy and feature server need the CA of Redis"
echo "The chart is in order."
