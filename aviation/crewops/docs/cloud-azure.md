<!-- Author: Animesh Kumar Dubey -->

# CrewOps on Azure

The same Helm chart runs on Azure Kubernetes Service; only the managed services and the identity wiring
change. Terraform is in [`deploy/terraform/azure`](../deploy/terraform/azure) and the Helm overrides in
[`deploy/helm/crewops/values-azure.yaml`](../deploy/helm/crewops/values-azure.yaml).

**Nothing has been deployed.** CI only runs `terraform fmt -check`, `terraform init -backend=false` and
`terraform validate`, renders the chart with `helm template`, and compares the chart's values with Terraform
([`deploy/check_cloud.py`](../deploy/check_cloud.py): secret names, the Kafka and Redis sign-in, the certificate
and health path of the load balancer, the Kubernetes version, Azure's subnets and event hubs).

## Services per component

| Component | Azure service | Notes |
|---|---|---|
| Kubernetes | AKS, Azure CNI with Calico network policy, workload identity and OIDC issuer on | CPU pool `cpu` (2 to 8 nodes) |
| GPU | `Standard_NC4as_T4_v3` pool (NVIDIA T4), tainted `nvidia.com/gpu`, 0 nodes by default | Scale up only when vLLM is needed |
| PostgreSQL 17 | Azure Database for PostgreSQL Flexible Server, private subnet and DNS zone | Zone-redundant HA with `high_availability = true` |
| Cache | Azure Managed Redis (`redis_sku`, Balanced_B0 by default), TLS on port 10000, access key | With a replica when `high_availability = true`. New customers cannot create the older Azure Cache for Redis since April 2026, and it ends in September 2028 |
| Kafka | Azure Event Hubs Premium, Kafka endpoint on 9093 (`kafka_mode = "eventhubs"`) | One event hub per topic and `.dlq` twin, 24 in all; Standard allows 10 in a namespace. The pods sign in with the connection string. Or Redpanda in the cluster, which costs less |
| MongoDB 8 | MongoDB Atlas on Azure (recommended) | Azure Cosmos DB for MongoDB (vCore) is the Azure-native option, but it implements only part of the MongoDB API: run the integration tests against it before switching |
| Object storage | Storage account with hierarchical namespace (ADLS Gen2): `lake` and `mlflow` containers | Shared keys off; access through the workload identity |
| Images | Azure Container Registry (Standard), AcrPull for the kubelet identity | |
| Secrets | Azure Key Vault (RBAC), read by the Secrets Store CSI driver | The chart's SecretProviderClass syncs it into the runtime Secret |
| Pod identity | Microsoft Entra Workload ID: a user-assigned identity federated with `system:serviceaccount:crewops:crewops` | Key Vault Secrets User, Storage Blob Data Contributor, Event Hubs Data Owner |
| Way in and TLS | Gateway API through Application Gateway for Containers (ALB controller, GatewayClass `azure-alb-external`), subnet `10.30.17.0/24` | `networkPolicy.loadBalancerCidrs` lets that subnet reach the gateway and console; Ingress is a fallback |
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
4. **Secrets.** Create the seven Key Vault entries listed by `terraform output key_vault_secret_names`; the pods wait
   until all of them exist. `db-password` is `postgres_admin_password`, `postgres-dsn`
   `postgresql://crewops:<password>@<postgres_fqdn>:5432/crewops`, `mongo-url` comes from Atlas, `redis-url` is
   `rediss://:<redis_access_key>@<redis_hostname>:10000/0` (Java and Python both use it), `kafka-sasl-password` is
   `kafka_connection_string` as it is, `roster-client-secret` the secret of the Keycloak client `crew-ops-api`, and
   `service-token` any long random string. Percent-encode special characters in the two addresses.
5. **Add-ons.** Install the Gateway API CRDs (standard channel, 1.5 or later), enable the Application Gateway
   for Containers ALB controller, KEDA (AKS add-on), cert-manager (below), managed
   Prometheus, and the NVIDIA device plugin if the GPU pool will be used.
   MLflow itself is not part of the chart: run the `crewops-mlflow` image where `config.mlflowTrackingUri` points, with
   `MLFLOW_SERVER_ALLOWED_HOSTS` set to that name and port (here `mlflow.mlops:5000`), or MLflow answers 403.
6. **Certificate.** The load balancer takes the certificate from the Secret `crewops-tls`, and cert-manager writes it:
   `values-azure.yaml` names the issuer `letsencrypt` on the Gateway. Install cert-manager after the Gateway API CRDs.
   Let's Encrypt checks the host over port 80, which the Gateway has open, so its name must lead to the load balancer
   first:

   ```bash
   helm upgrade --install cert-manager oci://quay.io/jetstack/charts/cert-manager -n cert-manager --create-namespace \
     --set crds.enabled=true --set config.gatewayAPI.enabled=true --wait
   kubectl apply -f - <<'EOF'
   apiVersion: cert-manager.io/v1
   kind: ClusterIssuer
   metadata: {name: letsencrypt}
   spec:
     acme:
       server: https://acme-v02.api.letsencrypt.org/directory
       email: you@example.com
       privateKeySecretRef: {name: letsencrypt-account}
       solvers:
         - http01:
             gatewayHTTPRoute:
               parentRefs: [{name: crewops, namespace: crewops, sectionName: http}]
   EOF
   ```

   After step 8, point the host at the address that `kubectl -n crewops get gateway crewops` shows, and
   `kubectl -n crewops get certificate` must become ready.
7. **Images.** Push the seven images to `terraform output acr_login_server`. Build `crewops-python` with
   `--build-arg EXTRAS=mlops,otel,cloud`, or it cannot open the lake.
8. **Install.** Fill `values-azure.yaml` from `terraform output` (Key Vault name, tenant id, identity client id),
   then `helm upgrade --install crewops deploy/helm/crewops -n crewops --create-namespace -f deploy/helm/crewops/values-azure.yaml`.
9. **Load the roster.** The chart's setup Job makes the network tables (Terraform made the topics); `kubectl -n crewops get job crewops-setup`
   must show it complete. Once roster-service is ready (it makes its own tables at its first start), load the
   simulated airline's roster, or no plan can be approved:
   `kubectl -n crewops exec deploy/crewops-ingest-service -- crewops roster seed`.
10. **GPU (optional, costs money).** `terraform apply -var gpu_node_count=1` and `--set vllm.enabled=true`
   (on a T4, use a smaller model or a quantised 7B).

## What has been tried, and what has not

- Tried without a cloud: `terraform validate` with azurerm 4.81, Redis with TLS and a password from Java, and the
  settings of the Kafka sign-in in both languages. The lake address picks the workload identity
  (`DefaultAzureCredential`), but no file was written to a real storage account.
- Not tried: Event Hubs, Azure Managed Redis, Key Vault, AKS, cert-manager. Expect to correct
  something on the first install.
- **Limit: Event Hubs keeps a message 90 days at most.** risk-engine and recovery-solver build their copy of the roster
  from all of `roster.changed.v1` at every start, so once the first changes are older than that a restarted pod misses
  them, and the solver answers "no plan" (`ROSTER_BEHIND`). For a longer life use Redpanda in the cluster.
- An approved change of the duty rules reaches roster-service only. risk-engine and recovery-solver keep
  `rules/part117.json` from their image, so build a new image for a new rule set.

## Logs, alerts, scanning and the way in

- **Way in.** The chart creates a Gateway (class `azure-alb-external`, with the `alb.networking.azure.io/*`
  annotations naming the ALB resource) and HTTPRoutes; the certificate is the Secret `crewops-tls` (step 6).
  The load balancer takes its health check from the pods' readiness probe. Envoy Gateway is the cloud-neutral alternative.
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

`high_availability = true` gives PostgreSQL a standby and the cache a replica; it changes no sizes. The CPU pool scales
between 2 and 8 nodes by itself, so the node rows are what 3 and 6 nodes cost. The prices of the cache and of Event Hubs
Premium could not be read when Terraform moved to them, so they are not in the totals: Event Hubs Premium is charged per
processing unit and costs far more than Standard did.

| Item | Dev (defaults) | Prod (as above) |
|---|---:|---:|
| AKS (Standard tier for the uptime SLA) | $73 | $73 |
| CPU nodes (3 × D4s_v5 dev, 6 prod) | $420 | $840 |
| PostgreSQL Flexible (D2ds_v5; zone-redundant HA in prod) | $140 | $280 |
| Azure Managed Redis (Balanced B0; with a replica in prod) | see the calculator | see the calculator |
| Event Hubs Premium (1 processing unit) | see the calculator | see the calculator |
| MongoDB Atlas (M10 dev; M30 prod) | $60 | $420 |
| Application Gateway for Containers | $30 | $60 |
| Storage, ACR, Key Vault | $30 | $50 |
| Managed Prometheus and Grafana, logs | $40 | $120 |
| **Total without GPU, cache and Event Hubs** | **about $790** | **about $1,840** |
| One NC4as_T4_v3 GPU node, if switched on | +$385 | +$385 |
