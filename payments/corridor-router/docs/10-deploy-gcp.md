<!-- Author: Animesh Kumar Dubey -->

# Deploying to Google Cloud

Read the [shared stages](07-deploy-to-the-cloud.md) first; this page fills in the Google Cloud commands.

## What Terraform creates

[deploy/terraform/gcp](../deploy/terraform/gcp): the APIs it needs, a VPC with Cloud NAT and private service access, a regional GKE cluster with Dataplane V2 (which enforces network policy), Workload Identity, private nodes, a CPU pool and an L4 GPU pool at zero nodes, Artifact Registry, Cloud SQL for PostgreSQL 16 on a private IP with TLS required, Memorystore for Redis with AUTH and TLS, Managed Service for Apache Kafka with the five topics, Secret Manager, a service account bound to the chart's Kubernetes service account, and a Cloud Storage bucket for MLflow artifacts.

## Steps

1. **Sign in and create the infrastructure.**
   ```bash
   gcloud auth application-default login
   cd payments/corridor-router/deploy/terraform/gcp
   cp terraform.tfvars.example terraform.tfvars    # set project_id
   terraform init && terraform plan -out tfplan && terraform apply tfplan
   ```
2. **Get cluster credentials.**
   ```bash
   gcloud container clusters get-credentials $(terraform output -raw cluster_name) --region asia-south1
   ```
3. **Push the images** to `$(terraform output -raw artifact_registry)` after
   `gcloud auth configure-docker asia-south1-docker.pkg.dev`.
4. **Install the add-ons:** External Secrets Operator with a `ClusterSecretStore` for Secret Manager using Workload Identity, and an OpenTelemetry Collector exporting to Cloud Trace. GKE installs the NVIDIA driver on the GPU pool itself; scale it with `terraform apply -var gpu_node_count=1` when you want vLLM.
5. **Store the secrets** in `$(terraform output -raw app_secret_id)`:
   - `REDIS_CONNECTION_STRING`: `<redis_host>:6378,ssl=true,ssl_ca_certs=/etc/redis-ca/ca.crt,password=<redis_auth_string>`, and `REDIS_URL`: `rediss://:<redis_auth_string>@<redis_host>:6378`
   - `REDIS_CA_CERT`: the output of `terraform output -raw redis_ca_certificates`. Memorystore has a certificate authority of its own for every instance; the chart gives the file to the gateway, the route policy and the feature server. A new one appears after about five years: add it before the old one ends
   - `KAFKA_SASL_USERNAME`: the app service account's email
   - `KAFKA_SASL_PASSWORD`: that service account's key, base64-encoded, as Google's Managed Kafka guide describes
   - `KAFKA_SASL_JAAS_CONFIG`: `org.apache.kafka.common.security.plain.PlainLoginModule required username="<email>" password="<base64 key>";`
   - the other keys from the shared guide.
6. **Add the certificate.** Terraform already turned the Gateway API on in the cluster. Put the certificate for `payouts.<your-domain>` in the Secret `corridor-router-tls`. Or let Certificate Manager issue it: create a certificate map, then set `publicRoute.tls.secretName: ""` and the annotation `networking.gke.io/certmap: <map name>` under `publicRoute.annotations`. Google refuses both together.
7. **Install the chart** with [values-gcp.yaml](../deploy/helm/corridor-router/values-gcp.yaml), filling in the registry, `app_service_account_email`, `cloudsql_private_ip`, the Kafka bootstrap address (`gcloud managed-kafka clusters describe`) and your OIDC issuer.
8. **Point DNS at the gateway:** an A record in Cloud DNS to the address in `kubectl -n corridor get gateway`.
9. **Check it** with the request in the shared guide.

## Google Cloud notes

- Google's load balancer asks for `/` unless it is told otherwise, and the gateway answers 401 there, so the chart adds a `HealthCheckPolicy` for `/readyz`. It also adds two addresses to `X-Forwarded-For`, the caller's and its own; `gateway.trustedProxies: 2` makes the gateway count the caller.
- Cloud Armor can sit in front of the load balancer through a `GCPBackendPolicy` for rate limits and IP rules.
- Identity Platform can replace Keycloak for operators, with the same role-mapping note as on Azure.
- Vertex AI can run the training job instead of the CronJob, logging to the same MLflow server.

[Back to the project](../README.md)
