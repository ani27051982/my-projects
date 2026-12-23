<!-- Author: Animesh Kumar Dubey -->

# CrewOps on Azure

The same Helm chart runs on Azure Kubernetes Service; only the managed services and the identity wiring
change. Terraform is in [`deploy/terraform/azure`](../deploy/terraform/azure) and the Helm overrides in
[`deploy/helm/crewops/values-azure.yaml`](../deploy/helm/crewops/values-azure.yaml).

**Nothing has been deployed.** CI only runs `terraform fmt -check`, `terraform init -backend=false` and
`terraform validate`, and renders the chart with `helm template`.

## Services per component

| Component | Azure service | Notes |
|---|---|---|
| Kubernetes | AKS, Azure CNI with Calico network policy, workload identity and OIDC issuer on | CPU pool `cpu` (2 to 8 nodes) |
| GPU | `Standard_NC4as_T4_v3` pool (NVIDIA T4), tainted `nvidia.com/gpu`, 0 nodes by default | Scale up only when vLLM or the GPU forecaster is needed |
| PostgreSQL 17 | Azure Database for PostgreSQL Flexible Server, private subnet and DNS zone | Zone-redundant HA with `high_availability = true` |
| Cache | Azure Cache for Redis (Standard C1 dev, Premium P1 prod), TLS only | Azure Managed Redis is the newer service; move once its Terraform resource settles |
| Kafka | Azure Event Hubs, Kafka endpoint on 9093 (`kafka_mode = "eventhubs"`) | One event hub per topic and `.dlq` twin; or Redpanda in the cluster |
| MongoDB 8 | MongoDB Atlas on Azure (recommended) | Azure Cosmos DB for MongoDB (vCore) is the Azure-native option, but it implements only part of the MongoDB API: run the integration tests against it before switching |
| Object storage | Storage account with hierarchical namespace (ADLS Gen2): `lake` and `mlflow` containers | Shared keys off; access through the workload identity |
| Images | Azure Container Registry (Standard), AcrPull for the kubelet identity | |
| Secrets | Azure Key Vault (RBAC), read by the Secrets Store CSI driver | The chart's SecretProviderClass syncs it into the runtime Secret |
| Pod identity | Microsoft Entra Workload ID: a user-assigned identity federated with `system:serviceaccount:crewops:crewops` | Key Vault Secrets User, Storage Blob Data Contributor, Event Hubs Data Owner |
| Way in and TLS | Gateway API through Application Gateway for Containers (ALB controller, GatewayClass `azure-alb-external`), subnet `10.30.8.0/24` | `networkPolicy.loadBalancerCidrs` lets that subnet reach the gateway and console; Ingress is a fallback |
| Metrics and traces | Azure Monitor managed Prometheus, Azure Managed Grafana, Application Insights (OTLP) | |
| Logs | Azure Monitor Logs (Container insights for stdout, Log Analytics workspace; OTLP logs through the Azure Monitor OpenTelemetry pipeline) | Or the chart's own collector, Loki and Alertmanager (`observability.*`) |
| Alerts | Azure Monitor managed Prometheus rule groups (the same rules as `files/prometheus-alerts.yml`), log search alerts, action groups to mail or Teams | The Loki log rules become log search alerts |
| Autoscaling | HPA on CPU; KEDA on Event Hubs lag through its Kafka endpoint | |
| Airflow | The official Airflow chart on AKS with the KubernetesExecutor | |
| Sign-in | Keycloak on AKS, or Microsoft Entra ID | |

## Steps

1. **State.** Create a storage account for state and uncomment the `backend "azurerm"` block.
2. **Apply.** `terraform init && terraform plan -var subscription_id=<id> -out plan && terraform apply plan`.
3. **MongoDB Atlas** on Azure in the same region with a private endpoint, or Cosmos DB for MongoDB (vCore)
   after the integration tests pass against it.
4. **Secrets.** Create the Key Vault entries listed by `terraform output key_vault_secret_names`
   (`postgres-dsn`, `mongo-url`, `redis-url`, `service-token`, `db-password`). Event Hubs needs SASL settings:
   add the connection string as `kafka-sasl-password` and pass `KAFKA_SECURITY_PROTOCOL=SASL_SSL` through
   `config.extra`.
5. **Add-ons.** Install the Gateway API CRDs (standard channel, 1.5 or later), enable the Application Gateway
   for Containers ALB controller, KEDA (AKS add-on), managed
   Prometheus, and the NVIDIA device plugin if the GPU pool will be used.
6. **Images.** Push the seven images to `terraform output acr_login_server`.
7. **Install.** Fill `values-azure.yaml` from `terraform output` (Key Vault name, tenant id, identity client id),
   then `helm upgrade --install crewops deploy/helm/crewops -n crewops --create-namespace -f deploy/helm/crewops/values-azure.yaml`.
8. **GPU (optional, costs money).** `terraform apply -var gpu_node_count=1` and `--set vllm.enabled=true`
   (on a T4, use a smaller model or a quantised 7B).

## Logs, alerts, scanning and the way in

- **Way in.** The chart creates a Gateway (class `azure-alb-external`, with the `alb.networking.azure.io/*`
  annotations naming the ALB resource) and HTTPRoutes; the certificate is the Secret `crewops-tls` (cert-manager
  or Key Vault). Envoy Gateway is the cloud-neutral alternative.
- **Logs.** Container insights sends every pod's stdout to a Log Analytics workspace. Query with KQL, for example
  `ContainerLogV2 | where ContainerName == "crew-ops-api" | where LogMessage has "ERROR"`.
- **Alerts.** Create a managed Prometheus rule group from `files/prometheus-alerts.yml` and log search alerts for
  the two log rules, with an action group for mail and chat.
- **Security scanning.** CI scans every image and the source dependencies with Syft and Grype before anything
  is pushed (see the runbook). In the cloud, keep the registry's own scanning on as a second look: Microsoft Defender for Containers on the registry.
- **Workload identity between services.** With Keycloak 26.6 or later, `workloadIdentity.enabled=true` lets
  crew-ops-api sign in to Keycloak with its Kubernetes service account token instead of a client secret; Keycloak
  must reach the AKS OIDC issuer (enable it with `--enable-oidc-issuer`). This is separate from Microsoft Entra Workload ID, which the pods use for Key Vault.

## Rough monthly cost (estimate)

Pay-as-you-go list prices in East US as last seen, 730 hours a month. **An estimate only**: check the Azure
pricing calculator before you rely on it.

| Item | Dev (defaults) | Prod (`high_availability = true`) |
|---|---:|---:|
| AKS (Standard tier for the uptime SLA) | $73 | $73 |
| CPU nodes (3 × D4s_v5 dev, 6 prod) | $420 | $840 |
| PostgreSQL Flexible (D2ds_v5; zone-redundant HA in prod) | $140 | $280 |
| Azure Cache for Redis (Standard C1; Premium P1 prod) | $100 | $410 |
| Event Hubs Standard (1 TU dev, 2 prod) | $25 | $50 |
| MongoDB Atlas (M10 dev; M30 prod) | $60 | $420 |
| Application Gateway for Containers | $30 | $60 |
| Storage, ACR, Key Vault | $30 | $50 |
| Managed Prometheus and Grafana, logs | $40 | $120 |
| **Total without GPU** | **about $920** | **about $2,300** |
| One NC4as_T4_v3 GPU node, if switched on | +$385 | +$385 |
