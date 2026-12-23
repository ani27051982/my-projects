<!-- Author: Animesh Kumar Dubey -->

# CrewOps on Google Cloud

The same Helm chart runs on GKE Standard with Dataplane V2. Terraform is in
[`deploy/terraform/gcp`](../deploy/terraform/gcp) and the Helm overrides in
[`deploy/helm/crewops/values-gcp.yaml`](../deploy/helm/crewops/values-gcp.yaml).

**Nothing has been deployed.** CI only runs `terraform fmt -check`, `terraform init -backend=false` and
`terraform validate`, and renders the chart with `helm template`.

## Services per component

| Component | Google Cloud service | Notes |
|---|---|---|
| Kubernetes | GKE Standard, regional, private nodes, Dataplane V2 (enforces NetworkPolicy), Gateway API on | CPU pool `cpu` (1 to 4 nodes per zone) |
| GPU | `g2-standard-8` pool with one NVIDIA L4, driver installed by GKE, tainted `nvidia.com/gpu`, 0 nodes | |
| PostgreSQL 17 | Cloud SQL for PostgreSQL (Enterprise), private IP only, TLS required | Regional HA with `high_availability = true` |
| Cache | Memorystore for Redis 7.2, AUTH and in-transit encryption | Standard HA tier in prod |
| Kafka | Managed Service for Apache Kafka (`kafka_mode = "managed"`) with the 12 topics and `.dlq` twins | Or Redpanda in the cluster |
| MongoDB 8 | MongoDB Atlas on Google Cloud (recommended), Private Service Connect | Firestore with MongoDB compatibility is the Google-native option, but it implements only part of the MongoDB API: run the integration tests against it before switching |
| Object storage | Cloud Storage: `lake` and `mlflow` buckets, uniform access, public access prevented, versioned | |
| Images | Artifact Registry (Docker) | Nodes read it through their service account |
| Secrets | Secret Manager, read by External Secrets Operator | Entries are created empty; values are set outside Terraform |
| Pod identity | GKE Workload Identity: `crewops/crewops` acts as the `crewops-workload` service account | Secret accessor, object user on the buckets, Managed Kafka client |
| Ingress and TLS | GKE Ingress (or Gateway) with a Google-managed certificate and Cloud Armor; global static IP `crewops-ip` | Google Front End ranges are allowed in `networkPolicy.loadBalancerCidrs` |
| Monitoring | Managed Service for Prometheus (PodMonitoring), Cloud Trace, Grafana | |
| Autoscaling | HPA on CPU, KEDA on Kafka lag | |
| Airflow | Cloud Composer, or the official Airflow chart on GKE | |
| Sign-in | Keycloak on GKE, or Identity Platform | |

## Steps

1. **State.** Create a GCS bucket for state and uncomment the `backend "gcs"` block.
2. **Apply.** `terraform init && terraform plan -var project_id=<project> -out plan && terraform apply plan`.
   The first apply also enables the required APIs.
3. **MongoDB Atlas** on Google Cloud in the same region with Private Service Connect.
4. **Secrets.** Add versions to the five secrets from `terraform output secret_ids`.
5. **Add-ons.** External Secrets Operator (`ClusterSecretStore` named `gcp-secret-manager`), KEDA, and a
   `ManagedCertificate` named `crewops-cert` for the host in `values-gcp.yaml`.
6. **Images.** Push the seven images to `terraform output artifact_registry`.
7. **Install.** Fill `values-gcp.yaml` from `terraform output`, then
   `helm upgrade --install crewops deploy/helm/crewops -n crewops --create-namespace -f deploy/helm/crewops/values-gcp.yaml`.
8. **GPU (optional, costs money).** `terraform apply -var project_id=<project> -var gpu_node_count=1` and
   `--set vllm.enabled=true`.

## Rough monthly cost (estimate)

On-demand list prices in `us-central1` as last seen, 730 hours a month. **An estimate only**: check the Google
Cloud pricing calculator before you rely on it.

| Item | Dev (defaults) | Prod (`high_availability = true`) |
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
