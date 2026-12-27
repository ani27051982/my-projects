<!-- Author: Animesh Kumar Dubey -->

# Deploying to Azure

Read the [shared stages](07-deploy-to-the-cloud.md) first; this page fills in the Azure commands.

## What Terraform creates

[deploy/terraform/azure](../deploy/terraform/azure): a resource group and virtual network, AKS with workload identity, Calico network policy and the Key Vault secrets provider, a GPU pool at zero nodes, Azure Container Registry with pull access for the cluster, PostgreSQL Flexible Server on a private subnet, Azure Managed Redis (TLS only), an Event Hubs namespace with the five topics, Key Vault, a user-assigned identity federated with the chart's service account, and a storage account for MLflow artifacts.

## Steps

1. **Sign in and create the infrastructure.**
   ```bash
   az login
   cd payments/corridor-router/deploy/terraform/azure
   cp terraform.tfvars.example terraform.tfvars    # set subscription_id
   terraform init && terraform plan -out tfplan && terraform apply tfplan
   ```
2. **Get cluster credentials.**
   ```bash
   az aks get-credentials -g $(terraform output -raw resource_group) -n $(terraform output -raw cluster_name)
   ```
3. **Push the images** to `$(terraform output -raw acr_login_server)` after `az acr login -n <registry name>`.
4. **Install the add-ons.** Add the ALB Controller for Application Gateway for Containers, External Secrets Operator, cert-manager and an OpenTelemetry Collector that exports to Application Insights. Install cert-manager with `--set config.gatewayAPI.enabled=true` and give it a Let's Encrypt `ClusterIssuer` named `letsencrypt` that proves the domain through Azure DNS (DNS-01; the chart opens no port 80 for HTTP-01). The values file puts its name on the Gateway, and cert-manager writes the certificate to `corridor-router-tls`. For vLLM later, install the NVIDIA device plugin and run `terraform apply -var gpu_node_count=1`.
5. **Store the secrets** in `$(terraform output -raw key_vault_name)`. You need the role Key Vault Secrets Officer on the vault. Key Vault allows only letters, digits and hyphens in a name, so write a hyphen for every underscore: `REDIS-CONNECTION-STRING`, `DATABASE-PASSWORD` and so on. The values:
   - `REDIS_CONNECTION_STRING`: `<redis_hostname>:10000,ssl=true,password=<redis_primary_key>`, and `REDIS_URL`: `rediss://:<redis_primary_key>@<redis_hostname>:10000`
   - `KAFKA_SASL_USERNAME`: the literal text `$ConnectionString`
   - `KAFKA_SASL_PASSWORD`: the `eventhubs_connection_string` output
   - `KAFKA_SASL_JAAS_CONFIG`: `org.apache.kafka.common.security.plain.PlainLoginModule required username="$ConnectionString" password="<connection string>";`
   - the other keys from the shared guide.

   Then create the namespace `corridor` and let External Secrets copy them into the Kubernetes Secret `corridor-router-secrets`, with the underscores back in the names. It signs in as the chart's service account, so the Secret appears only after step 6 has begun, and the pods wait for it:
   ```yaml
   apiVersion: external-secrets.io/v1
   kind: SecretStore
   metadata: {name: key-vault, namespace: corridor}
   spec:
     provider:
       azurekv:
         authType: WorkloadIdentity
         vaultUrl: https://<key_vault_name>.vault.azure.net
         tenantId: <tenant id>
         serviceAccountRef: {name: corridor-router}
   ---
   apiVersion: external-secrets.io/v1
   kind: ExternalSecret
   metadata: {name: corridor-router-secrets, namespace: corridor}
   spec:
     refreshInterval: 1h
     secretStoreRef: {name: key-vault, kind: SecretStore}
     target: {name: corridor-router-secrets}
     dataFrom:
       - find: {name: {regexp: "^[A-Z0-9-]+$"}}
         rewrite:
           - regexp: {source: "-", target: "_"}
   ```
6. **Install the chart** with [values-azure.yaml](../deploy/helm/corridor-router/values-azure.yaml), filling in the registry, `workload_identity_client_id`, `postgres_fqdn`, the Event Hubs namespace and your OIDC issuer.
7. **Point DNS at the gateway:** a CNAME record in Azure DNS from `payouts.<your-domain>` to the name shown by `kubectl -n corridor get gateway`.
8. **Check it** with the request in the shared guide.

## Azure notes

- Redis is Azure Managed Redis on port 10000. Azure Cache for Redis, on port 6380, is closed to new customers since April 2026 and ends in September 2028.
- Before you apply, check that the Kubernetes version in `variables.tf` is still in the [AKS release calendar](https://learn.microsoft.com/en-us/azure/aks/supported-kubernetes-versions).
- The chart adds a `HealthCheckPolicy`, so that the load balancer checks `/readyz` on the gateway's public port. Without it Azure would use the readiness probe, on a port that the network policy opens only for Prometheus.
- The Secrets Store CSI driver would not do here: it writes a Kubernetes Secret only while a pod mounts it as a volume, and the chart reads its secrets as environment variables.
- Event Hubs speaks the Kafka protocol on port 9093 with SASL_SSL and the PLAIN mechanism; the Standard tier is the smallest that supports it.
- Microsoft Entra ID can replace Keycloak for operators: set `config.oidc.issuerUri` to your tenant's issuer and give operators an app role named `operator` mapped into `realm_access.roles`, or adjust the role converter in `SecurityConfiguration`.
- Azure Machine Learning workspaces expose an MLflow-compatible tracking URI that works with the registry commands.

[Back to the project](../README.md)
