# Author: Animesh Kumar Dubey
output "resource_group" {
  value = azurerm_resource_group.main.name
}

output "cluster_name" {
  value = azurerm_kubernetes_cluster.main.name
}

output "acr_login_server" {
  value = azurerm_container_registry.main.login_server
}

output "postgres_fqdn" {
  value = azurerm_postgresql_flexible_server.main.fqdn
}

output "redis_hostname" {
  value = azurerm_managed_redis.main.hostname
}

output "redis_port" {
  value = azurerm_managed_redis.main.default_database[0].port
}

output "eventhubs_namespace" {
  value = azurerm_eventhub_namespace.main.name
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "workload_identity_client_id" {
  value = azurerm_user_assigned_identity.app.client_id
}

output "mlflow_storage_account" {
  value = azurerm_storage_account.mlflow.name
}

output "postgres_password" {
  value     = random_password.postgres.result
  sensitive = true
}

output "eventhubs_connection_string" {
  value     = azurerm_eventhub_namespace_authorization_rule.app.primary_connection_string
  sensitive = true
}

output "redis_primary_key" {
  value     = azurerm_managed_redis.main.default_database[0].primary_access_key
  sensitive = true
}
