#!/usr/bin/env bash
# Author: Animesh Kumar Dubey
# Lints the chart, renders it with every values file and with every option on, and checks the
# objects against the Kubernetes and custom-resource schemas. Needs helm and kubeconform.
set -euo pipefail
cd "$(dirname "$0")"
OUT="$(mktemp)"
CRDS='https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'

check() {
  echo "== $1"; shift
  helm lint commerce-platform "$@" >/dev/null
  helm template commerce commerce-platform "$@" > "$OUT"
  kubeconform -strict -summary -schema-location default -schema-location "$CRDS" < "$OUT"
  # The API server refuses a TLS block that names no certificate. The schemas do not see that.
  [ "$(grep -c 'mode: Terminate' "$OUT")" = "$(grep -cE 'certificateRefs: \[\{kind: Secret, name: [^ }]+\}' "$OUT")" ] \
    || { echo "a TLS block names no certificate"; exit 1; }
  # A setting that no values file has becomes an empty value, which the schemas accept.
  if grep -nF '$(DATABASE_PASSWORD)' "$OUT"; then echo "a password inside a URL breaks on some characters"; exit 1; fi
  if grep -nE 'value: *(null|<no value>)?\}?$' "$OUT"; then echo "an environment variable has no value"; exit 1; fi
}

check "default values"
for cloud in aws azure gcp; do
  check "$cloud" -f "commerce-platform/values-$cloud.yaml"
  # Google adds two addresses to X-Forwarded-For, the caller's and its own; the other two add one.
  proxies=1; if [ "$cloud" = gcp ]; then proxies=2; fi
  grep -q "TRUSTED_PROXIES, value: \"$proxies\"" "$OUT" \
    || { echo "all callers would count as the load balancer of $cloud"; exit 1; }
  # Its load balancer runs outside the cluster, so a rule for pods would shut it out.
  helm template commerce commerce-platform -f "commerce-platform/values-$cloud.yaml" \
    --show-only templates/networkpolicy.yaml | awk 'BEGIN {RS = "---"} /name: commerce-commerce-platform-gateway\n/' > "$OUT"
  grep -q ipBlock "$OUT" || { echo "the gateway does not admit the load balancer of $cloud"; exit 1; }
  # Every cloud serves HTTPS. AWS and Google Cloud take the certificate from their own service, so a
  # Kubernetes Secret there is one that nobody writes.
  helm template commerce commerce-platform -f "commerce-platform/values-$cloud.yaml" \
    --show-only templates/httproute.yaml > "$OUT"
  grep -q 'port: 443' "$OUT" || { echo "no HTTPS on $cloud"; exit 1; }
  case "$cloud" in
    azure) wanted='cert-manager.io/cluster-issuer: port:.80 sectionName:.https' unwanted='no such text' ;;
    # Neither load balancer takes the time limits of a route, and Google's no regular expression.
    aws) wanted='kind:.LoadBalancerConfiguration' unwanted='certificateRefs|timeouts:|RegularExpression' ;;
    gcp) wanted='networking.gke.io/certmap:' unwanted='certificateRefs|timeouts:|RegularExpression' ;;
  esac
  for text in $wanted; do
    grep -q "$text" "$OUT" || { echo "the public address of $cloud lacks $text"; exit 1; }
  done
  if grep -nE "$unwanted" "$OUT"; then echo "the load balancer of $cloud does not take this"; exit 1; fi
done
check "kind" -f ../kind/values-kind.yaml
check "every option" \
  --set secrets.create=true,secrets.values.DATABASE_PASSWORD=a,secrets.values.SERVICE_CLIENT_SECRET=b \
  --set vllm.enabled=true,vllm.lora.enabled=true,vllm.lora.artifactUri=runs:/1/adapter \
  --set mlflow.enabled=true,mlflow.artifactsDestination=s3://artifacts,referenceModel.enabled=true \
  --set networkPolicy.healthPort=true \
  --set jobs.knowledgeUpgrade.enabled=true,config.otelExporterOtlpEndpoint=http://collector:4318
kubeconform -strict -summary -schema-location default ../kind/neighbours.yaml
