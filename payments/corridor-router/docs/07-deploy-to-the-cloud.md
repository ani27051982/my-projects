<!-- Author: Animesh Kumar Dubey -->

# Deploying to AWS, Azure or Google Cloud

The same five stages work on every cloud. The cloud guides fill in the exact commands:

- [AWS guide](08-deploy-aws.md)
- [Azure guide](09-deploy-azure.md)
- [Google Cloud guide](10-deploy-gcp.md)
- [Recommended services per cloud](06-cloud-services.md)

Nothing in this repository creates cloud resources on its own. CI only formats and validates the Terraform. You run `terraform apply` yourself, in your own account, when you decide to.

## Before you start

Install these on your machine:

| Tool | Used for |
|---|---|
| Terraform 1.6 or later | Creating the cluster and managed services |
| kubectl and Helm 3 | Installing the chart |
| Docker | Building and pushing the images |
| The cloud's CLI: `aws`, `az` or `gcloud` | Signing in and getting cluster credentials |

You also need a domain name you control for the public API, and a Keycloak realm (or another OIDC provider) for operators. The local realm in [infra/keycloak](../infra/keycloak/corridor-realm.json) shows the clients and roles the platform expects: `operator` for the admin API, `merchant` for merchants that sign in, and `route-caller` and `route-admin` for the payout API's own client.

## Stage 1: create the infrastructure

```bash
cd payments/corridor-router/deploy/terraform/<aws|azure|gcp>
cp terraform.tfvars.example terraform.tfvars   # then edit it
terraform init
terraform plan -out tfplan                     # read the plan before applying
terraform apply tfplan
terraform output
```

Uncomment the `backend` block in `versions.tf` first if a team will share the state.

## Stage 2: build and push the images

The five images are the same on every cloud; only the registry changes.

```bash
cd payments/corridor-router/services
REGISTRY=<registry from terraform output>
TAG=0.3.0
docker build -t $REGISTRY/corridor-gateway:$TAG gateway-java
docker build -t $REGISTRY/corridor-payout-api:$TAG payout-api-java
docker build -t $REGISTRY/corridor-route-policy:$TAG route-policy
docker build -t $REGISTRY/corridor-feature-server:$TAG -f route-policy/Dockerfile.features route-policy
docker build -t $REGISTRY/corridor-trainer:$TAG -f route-policy/Dockerfile.train route-policy
for image in corridor-gateway corridor-payout-api corridor-route-policy corridor-feature-server corridor-trainer; do
  docker push $REGISTRY/$image:$TAG
done
```

For the Hugging Face reason model, build the route policy with `--build-arg WITH_HF=true` and set `routePolicy.reasonNormaliser: hf`.

## Stage 3: add the cluster add-ons

| Add-on | Why |
|---|---|
| A Gateway API controller | Public HTTPS for the gateway (each cloud guide names the class to use); on any other cluster, Envoy Gateway |
| External Secrets Operator | Copies secrets from the cloud's secret store into the `corridor-router-secrets` Secret |
| An OpenTelemetry Collector | Receives traces and logs on port 4318 and sends them to the cloud's services; [the local configuration](../infra/observability) shows how it masks account numbers |
| Prometheus Operator | Only for `monitoring.enabled: true`, which adds the scrape targets and alert rules |
| KubeRay operator | Only for `rayCluster.enabled: true` |
| The NVIDIA device plugin | Only if you scale the GPU pool up for vLLM |
| MLflow | Tracking server for the model registry, with the bucket from Terraform for artifacts. The values files expect a service named `mlflow` in the namespace `mlops`; since version 3.5 MLflow refuses host names that it does not know, so use the long address `mlflow.mlops.svc.cluster.local` or start it with `--allowed-hosts` |

## Stage 4: store the secrets

Create one secret in the cloud's secret store with these keys, and sync it into the `corridor` namespace as a Kubernetes Secret named `corridor-router-secrets`:

| Key | Value |
|---|---|
| `DATABASE_PASSWORD` | The `postgres_password` output of Terraform |
| `SERVICE_CLIENT_SECRET` | The secret of the `corridor-payout-api` client in Keycloak, which the payout API uses to call the route policy |
| `WEBHOOK_SIGNING_SECRET` | A long random string; merchants verify webhooks with it. There is no default |
| `MERCHANT_KEYS_JSON` | `{"corridor":{"security":{"api-keys":{"<api key>":"<merchant id>"}}}}`. Only these keys work; the demo key of the local stack does not |
| `REDIS_CONNECTION_STRING` | Feast format, for example `host:6379,ssl=true,password=<token>` |
| `REDIS_URL` | The same server for the gateway and the shared switches: `rediss://:<token>@host:6379` |
| `REDIS_CA_CERT` | Only on Google Cloud, where Redis has a certificate authority of its own (see its guide) |
| `PARTNER_SIGNING_PASSWORD` | Only with real partners: the password of the PKCS#12 file |
| `CLICKHOUSE_PASSWORD`, `DATABASE_READ_URL` | Only with analytics and the training data export |
| `SMTP_USER`, `SMTP_PASSWORD` | Only with the weekly report |
| `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD`, `KAFKA_SASL_JAAS_CONFIG` | Only on Azure and Google Cloud (see their guides) |

## Stage 5: install the chart

```bash
kubectl create namespace corridor
helm upgrade --install corridor-router payments/corridor-router/deploy/helm/corridor-router \
  --namespace corridor \
  -f payments/corridor-router/deploy/helm/corridor-router/values-<aws|azure|gcp>.yaml \
  --set images.registry=$REGISTRY --wait
```

The first install uses the model inside the image, because a new MLflow has no approved one.

Replace every `<...>` in the values file with the Terraform outputs first, or pass them with `--set`.

## Check it works

```bash
kubectl -n corridor get pods
curl -s https://payouts.<your-domain>/api/v1/payouts \
  -H 'X-Api-Key: <api key>' -H 'Idempotency-Key: first-cloud-payout' -H 'Content-Type: application/json' \
  -d '{"amount":2500,"sourceCurrency":"INR","targetCurrency":"EUR","purpose":"FAMILY",
       "beneficiaryName":"Asha Rao","beneficiaryAccount":"DE89370400440532013000"}'
```

This is a payout of 2,500 euros: `amount` is what the beneficiary receives, in the target currency. A `201` with `decisions[0].policyVersion` starting with `bandit-` means the gateway, the payout API, the route policy and the model are all working. The partners are still simulated. To connect a real one, set `config.partners.mode: http`, its address in `config.partners.urls`, and two Secrets: the client certificate (`tlsSecret`) and the signing key (`signing.secret`).

## Model releases in the cloud

1. The training CronJob runs nightly, logs the run in MLflow and registers a new version. A version that passes the off-policy gate gets the alias `candidate`.
2. To try it on live traffic (from the second model on, when a champion exists), set `routePolicy.modelFromRegistry.candidate: true` and the rollout to `shadow`, then `canary` through the operator API (`POST /api/v1/admin/routing/rollout`).
3. A person approves it: `python -m app.registry approve --version <n> --by <name>` moves the `champion` alias. After the first approval, set `routePolicy.modelFromRegistry.enabled: true` and upgrade the chart; from then on, restarting the route policy picks up the champion. Not earlier: without a champion the pods cannot start.
4. The kill switch (`POST /api/v1/admin/routing/kill-switch?enabled=true`) returns all routing to the cheapest-price rule at once.

## Tearing down

```bash
helm uninstall corridor-router -n corridor
cd payments/corridor-router/deploy/terraform/<cloud> && terraform destroy
```

Production settings (`environment = "prod"`) turn on deletion protection for the databases, so destroy stops there until you turn it off on purpose.

[Back to the project](../README.md)
