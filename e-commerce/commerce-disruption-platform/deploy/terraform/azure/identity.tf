# Author: Animesh Kumar Dubey
# Workload identity: one user-assigned managed identity per Kubernetes service account, trusted
# through a federated credential on the AKS OIDC issuer. Pods label themselves
# azure.workload.identity/use=true and their service account carries the identity's client id.

locals {
  workloads = {
    # External Secrets Operator reads Key Vault.
    external-secrets = {
      namespace       = "external-secrets"
      service_account = "external-secrets"
    }
    # Application Gateway for Containers controller (installed with Helm, see the guide).
    alb-controller = {
      namespace       = "azure-alb-system"
      service_account = "alb-controller-sa"
    }
    api-java = {
      namespace       = var.app_namespace
      service_account = "commerce-api"
    }
    agent-service = {
      namespace       = var.app_namespace
      service_account = "commerce-agent"
    }
    mlflow = {
      namespace       = var.app_namespace
      service_account = "commerce-mlflow"
    }
  }

  # Role assignments per workload: [role name, scope].
  workload_roles = {
    external-secrets-kv = {
      workload = "external-secrets"
      role     = "Key Vault Secrets User"
      scope    = azurerm_key_vault.this.id
    }
    alb-reader = {
      workload = "alb-controller"
      role     = "Reader"
      scope    = azurerm_kubernetes_cluster.this.node_resource_group_id
    }
    alb-config-manager = {
      workload = "alb-controller"
      role     = "AppGw for Containers Configuration Manager"
      scope    = azurerm_kubernetes_cluster.this.node_resource_group_id
    }
    alb-subnet = {
      workload = "alb-controller"
      role     = "Network Contributor"
      scope    = azurerm_subnet.alb.id
    }
    # For Entra ID (OAUTHBEARER) Kafka auth instead of the connection string.
    api-eventhubs-send = {
      workload = "api-java"
      role     = "Azure Event Hubs Data Sender"
      scope    = azurerm_eventhub_namespace.this.id
    }
    api-eventhubs-receive = {
      workload = "api-java"
      role     = "Azure Event Hubs Data Receiver"
      scope    = azurerm_eventhub_namespace.this.id
    }
    agent-artifacts-read = {
      workload = "agent-service"
      role     = "Storage Blob Data Reader"
      scope    = azurerm_storage_container.mlflow.id
    }
    mlflow-artifacts-write = {
      workload = "mlflow"
      role     = "Storage Blob Data Contributor"
      scope    = azurerm_storage_container.mlflow.id
    }
  }
}

resource "azurerm_user_assigned_identity" "workload" {
  for_each = local.workloads

  name                = "id-${each.key}-${local.name}"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  tags                = local.tags
}

resource "azurerm_federated_identity_credential" "workload" {
  for_each = local.workloads

  name                      = "aks-${each.key}"
  user_assigned_identity_id = azurerm_user_assigned_identity.workload[each.key].id
  audience                  = ["api://AzureADTokenExchange"]
  issuer                    = azurerm_kubernetes_cluster.this.oidc_issuer_url
  subject                   = "system:serviceaccount:${each.value.namespace}:${each.value.service_account}"
}

resource "azurerm_role_assignment" "workload" {
  for_each = local.workload_roles

  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.workload[each.value.workload].principal_id
  principal_type       = "ServicePrincipal"
}
