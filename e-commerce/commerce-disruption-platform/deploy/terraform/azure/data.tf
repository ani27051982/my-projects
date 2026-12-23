# Author: Animesh Kumar Dubey
# PostgreSQL flexible server (VNet-integrated), Azure Managed Redis (private endpoint) and an
# Event Hubs namespace whose Kafka endpoint replaces the Kafka cluster.

# --- PostgreSQL -----------------------------------------------------------------------------

resource "random_password" "db" {
  length = 32
  # Letters and digits only: the agent service puts the password into a postgresql:// URL.
  special = false
}

resource "azurerm_postgresql_flexible_server" "this" {
  name                = "psql-${local.unique}"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  version             = var.postgres_version
  sku_name            = var.postgres_sku_name
  storage_mb          = var.postgres_storage_mb
  auto_grow_enabled   = true
  zone                = "1"
  tags                = local.tags

  # Private access only: the server lives in its delegated subnet and resolves through the
  # private DNS zone linked to the VNet.
  delegated_subnet_id           = azurerm_subnet.postgres.id
  private_dns_zone_id           = azurerm_private_dns_zone.postgres.id
  public_network_access_enabled = false

  administrator_login = "commerce"
  # The password is also in Terraform state; keep state in a private, encrypted backend.
  administrator_password = random_password.db.result

  authentication {
    password_auth_enabled         = true
    active_directory_auth_enabled = false
  }

  # Production: geo-redundant backups, longer retention and a zone-redundant high_availability block.
  backup_retention_days        = var.postgres_backup_retention_days
  geo_redundant_backup_enabled = false

  lifecycle {
    ignore_changes = [zone]
  }

  depends_on = [azurerm_private_dns_zone_virtual_network_link.postgres]
}

# "commerce" for the API and LangGraph checkpoints, plus databases for MLflow and Keycloak.
resource "azurerm_postgresql_flexible_server_database" "this" {
  for_each = toset(["commerce", "mlflow", "keycloak"])

  name      = each.key
  server_id = azurerm_postgresql_flexible_server.this.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# --- Azure Managed Redis --------------------------------------------------------------------
# Azure Cache for Redis is being retired in favour of Azure Managed Redis. The API connects with
# rediss://:<access-key>@<host>:10000; the full URL is stored in Key Vault as "redis-url".

resource "azurerm_managed_redis" "this" {
  name                      = "redis-${local.unique}"
  location                  = azurerm_resource_group.this.location
  resource_group_name       = azurerm_resource_group.this.name
  sku_name                  = var.redis_sku_name
  high_availability_enabled = var.redis_high_availability
  public_network_access     = "Disabled"
  tags                      = local.tags

  default_database {
    # One endpoint for a non-cluster-aware client (Spring Data Redis with a single URL).
    clustering_policy = "EnterpriseCluster"
    client_protocol   = "Encrypted"
    eviction_policy   = "VolatileLRU"
    # Access keys keep the API unchanged. Production: Entra ID authentication instead.
    access_keys_authentication_enabled = true
  }
}

resource "azurerm_private_endpoint" "redis" {
  name                = "pe-redis-${local.name}"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  subnet_id           = azurerm_subnet.private_endpoints.id
  tags                = local.tags

  private_service_connection {
    name                           = "redis"
    private_connection_resource_id = azurerm_managed_redis.this.id
    subresource_names              = ["redisEnterprise"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "redis"
    private_dns_zone_ids = [azurerm_private_dns_zone.redis.id]
  }
}

# --- Event Hubs (Kafka endpoint) ------------------------------------------------------------
# Each event hub is a Kafka topic. Clients use SASL_SSL + PLAIN on port 9093 with the user
# "$ConnectionString" and a connection string as the password (stored in Key Vault).

resource "azurerm_eventhub_namespace" "this" {
  name                          = "evh-${local.unique}"
  location                      = azurerm_resource_group.this.location
  resource_group_name           = azurerm_resource_group.this.name
  sku                           = var.eventhubs_sku
  capacity                      = var.eventhubs_capacity
  minimum_tls_version           = "1.2"
  local_authentication_enabled  = true
  public_network_access_enabled = true
  tags                          = local.tags
}

resource "azurerm_eventhub" "topics" {
  # Every topic the services use. A dead-letter topic needs as many partitions as its topic.
  for_each = toset(flatten([
    for name in ["operational-events", "case-events", "investigation-requests",
      "investigation-progress", "investigation-results"
    ] : ["commerce.${name}", "commerce.${name}.dlt"]
  ]))

  name              = each.key
  namespace_id      = azurerm_eventhub_namespace.this.id
  partition_count   = 3
  message_retention = 7
}

# Send + listen only; the application never manages the namespace.
resource "azurerm_eventhub_namespace_authorization_rule" "app" {
  name                = "commerce-app"
  namespace_name      = azurerm_eventhub_namespace.this.name
  resource_group_name = azurerm_resource_group.this.name
  listen              = true
  send                = true
  manage              = false
}
