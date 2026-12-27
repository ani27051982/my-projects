# Author: Animesh Kumar Dubey
# CrewOps on Azure: AKS with a CPU pool and a GPU pool that starts at zero, PostgreSQL Flexible Server 17,
# Azure Managed Redis, Event Hubs with its Kafka endpoint (or Redpanda in the cluster), Blob Storage for the
# lake and MLflow, ACR, Key Vault (read by the Secrets Store CSI driver) and Microsoft Entra Workload ID.
# MongoDB runs on MongoDB Atlas on Azure (see docs/cloud-azure.md); Azure Cosmos DB for MongoDB is the
# Azure-native option, with the compatibility caveats noted there. Its connection string goes into the
# mongo-url entry of Key Vault. Checked in CI with fmt and validate only; nothing here has been applied.

locals {
  prefix = "${var.name}-${var.environment}"
  flat   = replace("${var.name}${var.environment}", "-", "")

  # Key Vault entries the Helm chart's SecretProviderClass reads (values are set outside Terraform). The same names
  # stand in values-azure.yaml under externalSecrets.keys; deploy/check_cloud.py compares the two.
  secrets = [
    "postgres-dsn", "mongo-url", "redis-url", "service-token", "db-password", "roster-client-secret",
    "kafka-sasl-password",
  ]

  # The release's service account, and the one crew-ops-api gets of its own with workloadIdentity.enabled.
  service_accounts = [var.service_account, "${var.service_account}-crew-ops-api"]

  tags = {
    project     = var.name
    environment = var.environment
    managed-by  = "terraform"
  }
}

data "azurerm_client_config" "current" {}

resource "random_string" "suffix" {
  length  = 5
  upper   = false
  special = false
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.prefix}"
  location = var.location
  tags     = local.tags
}

# ---------------------------------------------------------------- network
resource "azurerm_virtual_network" "main" {
  name                = "vnet-${local.prefix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  address_space       = ["10.30.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "aks" {
  name                 = "aks"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.30.0.0/20"]
}

# Application Gateway for Containers sends traffic to pods from this subnet (networkPolicy.loadBalancerCidrs).
resource "azurerm_subnet" "alb" {
  name                 = "alb"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.30.17.0/24"]

  delegation {
    name = "alb"

    service_delegation {
      name    = "Microsoft.ServiceNetworking/trafficControllers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "postgres" {
  name                 = "postgres"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.30.16.0/24"]

  delegation {
    name = "postgres"

    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_private_dns_zone" "postgres" {
  name                = "${local.prefix}.private.postgres.database.azure.com"
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "postgres" {
  name                  = "postgres"
  private_dns_zone_name = azurerm_private_dns_zone.postgres.name
  resource_group_name   = azurerm_resource_group.main.name
  virtual_network_id    = azurerm_virtual_network.main.id
}

# ---------------------------------------------------------------- kubernetes
resource "azurerm_kubernetes_cluster" "main" {
  name                      = "aks-${local.prefix}"
  location                  = azurerm_resource_group.main.location
  resource_group_name       = azurerm_resource_group.main.name
  dns_prefix                = local.prefix
  kubernetes_version        = var.kubernetes_version
  oidc_issuer_enabled       = true
  workload_identity_enabled = true
  tags                      = local.tags

  default_node_pool {
    name                 = "cpu"
    vm_size              = var.cpu_vm_size
    vnet_subnet_id       = azurerm_subnet.aks.id
    auto_scaling_enabled = true
    min_count            = 2
    max_count            = 8
    node_labels          = { workload = "cpu" }
  }

  identity {
    type = "SystemAssigned"
  }

  network_profile {
    network_plugin = "azure"
    network_policy = "calico"
  }

  key_vault_secrets_provider {
    secret_rotation_enabled = true
  }
}

resource "azurerm_kubernetes_cluster_node_pool" "gpu" {
  name                  = "gpu"
  kubernetes_cluster_id = azurerm_kubernetes_cluster.main.id
  vm_size               = "Standard_NC4as_T4_v3"
  vnet_subnet_id        = azurerm_subnet.aks.id
  auto_scaling_enabled  = true
  min_count             = 0
  max_count             = 2
  node_count            = var.gpu_node_count
  node_labels           = { workload = "gpu" }
  node_taints           = ["nvidia.com/gpu=true:NoSchedule"]
  tags                  = local.tags
}

# ---------------------------------------------------------------- images
resource "azurerm_container_registry" "main" {
  name                = "acr${local.flat}${random_string.suffix.result}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = "Standard"
  admin_enabled       = false
  tags                = local.tags
}

resource "azurerm_role_assignment" "aks_pull" {
  scope                = azurerm_container_registry.main.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_kubernetes_cluster.main.kubelet_identity[0].object_id
}

# ---------------------------------------------------------------- PostgreSQL
resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "azurerm_postgresql_flexible_server" "main" {
  name                          = "psql-${local.prefix}-${random_string.suffix.result}"
  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  version                       = "17"
  delegated_subnet_id           = azurerm_subnet.postgres.id
  private_dns_zone_id           = azurerm_private_dns_zone.postgres.id
  public_network_access_enabled = false
  administrator_login           = "crewops"
  administrator_password        = random_password.postgres.result
  sku_name                      = "GP_Standard_D2ds_v5"
  storage_mb                    = 65536
  backup_retention_days         = 7
  zone                          = "1"
  tags                          = local.tags

  dynamic "high_availability" {
    for_each = var.high_availability ? [1] : []

    content {
      mode = "ZoneRedundant"
    }
  }

  depends_on = [azurerm_private_dns_zone_virtual_network_link.postgres]
}

resource "azurerm_postgresql_flexible_server_database" "crewops" {
  name      = "crewops"
  server_id = azurerm_postgresql_flexible_server.main.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# ---------------------------------------------------------------- cache
# Azure Managed Redis: since April 2026 a new customer cannot create an Azure Cache for Redis any more, and that
# service ends in September 2028. TLS on port 10000. NoCluster, because the services use plain (not cluster) clients.
resource "azurerm_managed_redis" "main" {
  name                      = "redis-${local.prefix}-${random_string.suffix.result}"
  location                  = azurerm_resource_group.main.location
  resource_group_name       = azurerm_resource_group.main.name
  sku_name                  = var.redis_sku
  high_availability_enabled = var.high_availability
  tags                      = local.tags

  default_database {
    access_keys_authentication_enabled = true
    client_protocol                    = "Encrypted"
    clustering_policy                  = "NoCluster"
    eviction_policy                    = "VolatileLRU"
  }
}

# ---------------------------------------------------------------- Kafka (Event Hubs)
resource "azurerm_eventhub_namespace" "main" {
  count               = var.kafka_mode == "eventhubs" ? 1 : 0
  name                = "evh-${local.prefix}-${random_string.suffix.result}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "Premium" # Standard allows 10 event hubs in a namespace; the topics and their .dlq twins are 24
  capacity            = 1
  minimum_tls_version = "1.2"
  tags                = local.tags
}

resource "azurerm_eventhub" "topics" {
  for_each        = var.kafka_mode == "eventhubs" ? toset(concat(var.topics, [for t in var.topics : "${t}.dlq"])) : toset([])
  name            = each.value
  namespace_id    = azurerm_eventhub_namespace.main[0].id
  partition_count = 3
  # The roster copies in risk-engine and recovery-solver need every roster change; 90 days is the most Event Hubs keeps.
  message_retention = each.value == "roster.changed.v1" ? 90 : 7
}

resource "azurerm_eventhub_namespace_authorization_rule" "app" {
  count               = var.kafka_mode == "eventhubs" ? 1 : 0
  name                = "crewops-app"
  namespace_name      = azurerm_eventhub_namespace.main[0].name
  resource_group_name = azurerm_resource_group.main.name
  listen              = true
  send                = true
  manage              = false
}

# ---------------------------------------------------------------- object storage
resource "azurerm_storage_account" "data" {
  name                            = "st${local.flat}${random_string.suffix.result}"
  resource_group_name             = azurerm_resource_group.main.name
  location                        = azurerm_resource_group.main.location
  account_tier                    = "Standard"
  account_replication_type        = "ZRS"
  is_hns_enabled                  = true
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false
  tags                            = local.tags
}

resource "azurerm_storage_container" "data" {
  for_each              = toset(["lake", "mlflow"])
  name                  = each.value
  storage_account_id    = azurerm_storage_account.data.id
  container_access_type = "private"
}

# ---------------------------------------------------------------- secrets and identity
resource "azurerm_key_vault" "main" {
  name                       = "kv-${local.flat}-${random_string.suffix.result}"
  location                   = azurerm_resource_group.main.location
  resource_group_name        = azurerm_resource_group.main.name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  purge_protection_enabled   = var.environment == "prod"
  soft_delete_retention_days = 7
  tags                       = local.tags
}

resource "azurerm_user_assigned_identity" "workloads" {
  name                = "id-${local.prefix}-workloads"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_federated_identity_credential" "workloads" {
  for_each            = toset(local.service_accounts)
  name                = each.value
  resource_group_name = azurerm_resource_group.main.name
  parent_id           = azurerm_user_assigned_identity.workloads.id
  audience            = ["api://AzureADTokenExchange"]
  issuer              = azurerm_kubernetes_cluster.main.oidc_issuer_url
  subject             = "system:serviceaccount:${var.namespace}:${each.value}"
}

resource "azurerm_role_assignment" "workloads_secrets" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.workloads.principal_id
}

resource "azurerm_role_assignment" "workloads_storage" {
  scope                = azurerm_storage_account.data.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.workloads.principal_id
}

resource "azurerm_role_assignment" "workloads_eventhubs" {
  count                = var.kafka_mode == "eventhubs" ? 1 : 0
  scope                = azurerm_eventhub_namespace.main[0].id
  role_definition_name = "Azure Event Hubs Data Owner"
  principal_id         = azurerm_user_assigned_identity.workloads.principal_id
}
