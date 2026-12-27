<!-- Author: Animesh Kumar Dubey -->

# CrewOps on Google Cloud

The same Helm chart runs on GKE Standard with Dataplane V2. Terraform is in
[`deploy/terraform/gcp`](../deploy/terraform/gcp) and the Helm overrides in
[`deploy/helm/crewops/values-gcp.yaml`](../deploy/helm/crewops/values-gcp.yaml).

**Nothing has been deployed.** CI only runs `terraform fmt -check`, `terraform init -backend=false` and
`terraform validate`, renders the chart with `helm template`, and compares the chart's values with Terraform
([`deploy/check_cloud.py`](../deploy/check_cloud.py): secret names, the Kafka and Redis sign-in, the certificate
and health path of the load balancer, the Kubernetes version, Azure's subnets and event hubs).

## Services per component

| Component | Google Cloud service | Notes |
|---|---|---|
| Kubernetes | GKE Standard, regional, private nodes, Dataplane V2 (enforces NetworkPolicy), Gateway API on | CPU pool `cpu` (1 to 4 nodes per zone) |
| GPU | `g2-standard-8` pool with one NVIDIA L4, driver installed by GKE, tainted `nvidia.com/gpu`, 0 nodes | |
| PostgreSQL 17 | Cloud SQL for PostgreSQL (Enterprise), private IP only, TLS required | Regional HA with `high_availability = true` |
| Cache | Memorystore for Redis 7.2, AUTH and in-transit encryption (port 6378) | Signed by a certificate authority of its own (`config.redisCaCert`); Standard HA tier with `high_availability = true` |
| Kafka | Managed Service for Apache Kafka (`kafka_mode = "managed"`) with the 12 topics and `.dlq` twins | The pods sign in with a key of the workload service account. Or Redpanda in the cluster |
| MongoDB 8 | MongoDB Atlas on Google Cloud (recommended), Private Service Connect | Firestore with MongoDB compatibility is the Google-native option, but it implements only part of the MongoDB API: run the integration tests against it before switching |
| Object storage | Cloud Storage: `lake` and `mlflow` buckets, uniform access, public access prevented, versioned | |
| Images | Artifact Registry (Docker) | Nodes read it through their service account |
| Secrets | Secret Manager, read by External Secrets Operator | Entries are created empty; values are set outside Terraform |
| Pod identity | GKE Workload Identity: `crewops/crewops` acts as the `crewops-workload` service account | Secret accessor, object user on the buckets, Managed Kafka client |
| Way in and TLS | Gateway API through the GKE Gateway controller (GatewayClass `gke-l7-global-external-managed`), Certificate Manager map `crewops-certmap`, Cloud Armor; global static IP `crewops-ip` | Google Front End ranges are allowed in `networkPolicy.loadBalancerCidrs`; Ingress is a fallback |
| Metrics and traces | Managed Service for Prometheus (PodMonitoring), Cloud Trace (OTLP), Grafana | |
| Logs | Cloud Logging (GKE sends stdout by default; the JSON lines become structured entries), Logs Explorer | Or the chart's own collector, Loki and Alertmanager (`observability.*`) |
| Alerts | Managed Service for Prometheus rules (the same as `files/prometheus-alerts.yml`, as `Rules` resources), log-based alerting policies, notification channels to mail or chat | The Loki log rules become log-based alerts |
| Autoscaling | HPA on CPU, KEDA on Kafka lag | |
| Airflow | Cloud Composer, or the official Airflow chart on GKE | |
| Sign-in | Keycloak on GKE, or Identity Platform | |

## Steps

1. **State.** Create a GCS bucket for state and uncomment the `backend "gcs"` block.
2. **Apply.** `terraform init && terraform plan -var project_id=<project> -out plan && terraform apply plan`.
   The first apply also enables the required APIs.
3. **MongoDB Atlas** on Google Cloud in the same region with Private Service Connect.
4. **Secrets.** Add a version to each of the seven secrets from `terraform output secret_ids`; while one is empty,
   External Secrets makes no Secret at all. `db-password` is `postgres_password`, `postgres-dsn`
   `postgresql://crewops:<password>@<postgres_private_ip>:5432/crewops`, `mongo-url` comes from Atlas, `redis-url` is
   `rediss://:<redis_auth_string>@<redis_host>:6378/0?ssl_ca_certs=/etc/crewops/redis/ca.pem` (Java and Python both use
   it), `roster-client-secret` the secret of the Keycloak client `crew-ops-api`, and `service-token` any long random
   string. `kafka-sasl-password` is a key of the workload service account, base64 encoded on one line:

   ```bash
   gcloud iam service-accounts keys create key.json --iam-account="$(terraform output -raw workload_service_account)"
   base64 -w0 key.json
   ```

   That key does not expire, and an organization policy may forbid such keys. The sign-in without a key
   (`OAUTHBEARER` with Google's login library) is not built here. The names hold the environment (`crewops-dev-...`):
   with `environment = "prod"` change `externalSecrets.keys` in `values-gcp.yaml` too.
5. **Add-ons.** Enable the GKE Gateway API (`--gateway-api=standard`), External Secrets Operator (`ClusterSecretStore` named `gcp-secret-manager`), and KEDA. For TLS, make
   a Certificate Manager map named `crewops-certmap` with a certificate for the host in `values-gcp.yaml` (a
   `ManagedCertificate` works for Ingress only, not for a Gateway):

   ```bash
   gcloud services enable certificatemanager.googleapis.com
   gcloud certificate-manager certificates create crewops-cert --domains=crewops.example.com
   gcloud certificate-manager maps create crewops-certmap
   gcloud certificate-manager maps entries create crewops-entry --map=crewops-certmap \
     --certificates=crewops-cert --hostname=crewops.example.com
   ```

   MLflow itself is not part of the chart: run the `crewops-mlflow` image where `config.mlflowTrackingUri` points, with
   `MLFLOW_SERVER_ALLOWED_HOSTS` set to that name and port (here `mlflow.mlops:5000`), or MLflow answers 403.
6. **Images.** Push the seven images to `terraform output artifact_registry`. Build `crewops-python` with
   `--build-arg EXTRAS=mlops,otel,cloud`, or it cannot open the lake.
7. **Install.** Fill `values-gcp.yaml` from `terraform output`, write the cache's certificate authority to a file
   (`terraform output -raw redis_ca_certs > redis-ca.pem`), then
   `helm upgrade --install crewops deploy/helm/crewops -n crewops --create-namespace -f deploy/helm/crewops/values-gcp.yaml --set-file config.redisCaCert=redis-ca.pem`.
   Google's load balancer ends every answer after 30 seconds unless told otherwise. A briefing may take 55 seconds, and
   the event stream (`/api/v1/stream`) stays open for 30 minutes. The api-gateway limits all other calls by itself, so
   give the load balancer more time:

   ```bash
   kubectl apply -f - <<'EOF'
   apiVersion: networking.gke.io/v1
   kind: GCPBackendPolicy
   metadata: {name: crewops-api-gateway, namespace: crewops}
   spec:
     default: {timeoutSec: 1860}
     targetRef: {group: "", kind: Service, name: crewops-api-gateway}
   EOF
   ```

8. **Load the roster.** The chart's setup Job makes the network tables (Terraform made the topics); `kubectl -n crewops get job crewops-setup`
   must show it complete. Once roster-service is ready (it makes its own tables at its first start), load the
   simulated airline's roster, or no plan can be approved:
   `kubectl -n crewops exec deploy/crewops-ingest-service -- crewops roster seed`.
9. **GPU (optional, costs money).** `terraform apply -var project_id=<project> -var gpu_node_count=1` and
   `--set vllm.enabled=true`.

## What has been tried, and what has not

- Tried without a cloud: `terraform validate` with the google provider 6.50, Redis with TLS, a password and an own
  certificate authority from Java, and the settings of the Kafka sign-in in both languages.
- Not tried: Memorystore, Managed Service for Apache Kafka, Cloud Storage, GKE. Expect to correct something on the first
  install. Google's guide does not say which name Memorystore's certificate carries; both languages check the name, so
  if they refuse the IP address, look there first.
- An approved change of the duty rules reaches roster-service only. risk-engine and recovery-solver keep
  `rules/part117.json` from their image, so build a new image for a new rule set.

## Logs, alerts, scanning and the way in

- **Way in.** The chart creates a Gateway (class `gke-l7-global-external-managed`, the static IP as a
  `NamedAddress`, the Certificate Manager map as an annotation) and HTTPRoutes. The chart adds a `HealthCheckPolicy` for
  both services, because the load balancer asks for `/` otherwise and the api-gateway answers 401 there. Attach Cloud
  Armor in the `GCPBackendPolicy` of step 7 (`securityPolicy`); a Service takes only one such policy. Google's pages do
  not say whether this controller honours the time limits in an HTTPRoute.
- **Logs.** GKE's logging agent sends every container's stdout to Cloud Logging; JSON lines become structured
  entries with their `severity`. Query in Logs Explorer, for example
  `resource.labels.container_name="crew-ops-api" severity>=ERROR`.
- **Alerts.** Convert `files/prometheus-alerts.yml` to Managed Service for Prometheus `Rules`, and add log-based
  alerting policies for the two log rules.
- **Security scanning.** CI scans every image and the source dependencies with Syft and Grype before anything
  is pushed (see the runbook). In the cloud, keep the registry's own scanning on as a second look: Artifact Analysis (container scanning) on Artifact Registry.
- **Workload identity between services.** With Keycloak 26.6 or later, `workloadIdentity.enabled=true` lets
  crew-ops-api sign in to Keycloak with its Kubernetes service account token instead of a client secret; the GKE
  cluster issuer is public, so Keycloak can read its keys. This is separate from GKE Workload Identity, which the pods use for Google Cloud APIs.

## Rough monthly cost (estimate)

On-demand list prices in `us-central1` as last seen, 730 hours a month. **An estimate only**: check the Google
Cloud pricing calculator before you rely on it.

`high_availability = true` makes Cloud SQL regional and the cache a Standard HA one; it changes no sizes. The CPU pool
scales between 1 and 4 nodes per zone by itself (the node rows are what 3 and 6 nodes cost). The 5 GB cache and the
larger Kafka cluster of the prod column are fixed numbers in `main.tf` (`memory_size_gb`, `capacity_config`): raise them
there.

| Item | Dev (defaults) | Prod (as above) |
|---|---:|---:|
| GKE cluster fee (regional) | $73 | $73 |
| CPU nodes (3 × e2-standard-4 dev, 6 prod) | $295 | $590 |
| Cloud NAT and load balancer | $55 | $80 |
| Cloud SQL (2 vCPU, 7.5 GB; regional HA in prod) | $110 | $220 |
| Memorystore (Basic 1 GB; Standard HA 5 GB prod) | $36 | $250 |
| Managed Kafka (3 vCPU, 3 GB, storage) | $260 | $520 |
| MongoDB Atlas (M10 dev; M30 prod) | $60 | $400 |
| Cloud Storage, Artifact Registry, Secret Manager | $10 | $30 |
| Managed Prometheus, Cloud Trace, logs | $40 | $120 |
| **Total without GPU** | **about $940** | **about $2,280** |
| One g2-standard-8 (L4) GPU node, if switched on | +$620 | +$620 |
