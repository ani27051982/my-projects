<!-- Author: Animesh Kumar Dubey -->

# Deploying to Azure

Read the [shared stages](07-deploy-to-the-cloud.md) first; this page fills in the Azure commands.

## What Terraform creates

[deploy/terraform/azure](../deploy/terraform/azure): a resource group and virtual network, AKS with workload identity, Calico network policy and the Key Vault secrets provider, a GPU pool at zero nodes, Azure Container Registry with pull access for the cluster, PostgreSQL Flexible Server on a private subnet, Azure Cache for Redis (TLS only), an Event Hubs namespace with the two topics, Key Vault, a user-assigned identity federated with the chart's service account, and a storage account for MLflow artifacts.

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
4. **Install the add-ons.** The Key Vault CSI driver is already on. Add the ALB Controller for Application Gateway for Containers, cert-manager with a Let's Encrypt `ClusterIssuer` named `letsencrypt`, and an OpenTelemetry Collector that exports to Application Insights. For vLLM later, install the NVIDIA device plugin and run `terraform apply -var gpu_node_count=1`.
5. **Store the secrets** in `$(terraform output -raw key_vault_name)`:
   - `REDIS_CONNECTION_STRING`: `<redis_hostname>:6380,ssl=true,password=<redis_primary_key>`, and `REDIS_URL`: `rediss://:<redis_primary_key>@<redis_hostname>:6380`
   - `KAFKA_SASL_USERNAME`: the literal text `$ConnectionString`
   - `KAFKA_SASL_PASSWORD`: the `eventhubs_connection_string` output
   - `KAFKA_SASL_JAAS_CONFIG`: `org.apache.kafka.common.security.plain.PlainLoginModule required username="$ConnectionString" password="<connection string>";`
   - the other keys from the shared guide.

   Create a `SecretProviderClass` that uses the workload identity's client ID and syncs them into the Kubernetes Secret `corridor-router-secrets`.
6. **Install the chart** with [values-azure.yaml](../deploy/helm/corridor-router/values-azure.yaml), filling in the registry, `workload_identity_client_id`, `postgres_fqdn`, the Event Hubs namespace and your OIDC issuer.
7. **Point DNS at the gateway:** a CNAME record in Azure DNS from `payouts.<your-domain>` to the name shown by `kubectl -n corridor get gateway`.
8. **Check it** with the request in the shared guide.

## Azure notes

- Event Hubs speaks the Kafka protocol on port 9093 with SASL_SSL and the PLAIN mechanism; the Standard tier is the smallest that supports it.
- Microsoft Entra ID can replace Keycloak for operators: set `config.oidc.issuerUri` to your tenant's issuer and give operators an app role named `operator` mapped into `realm_access.roles`, or adjust the role converter in `SecurityConfiguration`.
- Azure Machine Learning workspaces expose an MLflow-compatible tracking URI that works with the registry commands.

[Back to the project](../README.md)
