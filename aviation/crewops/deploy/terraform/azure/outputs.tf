# Author: Animesh Kumar Dubey
# Values for deploy/helm/crewops/values-azure.yaml.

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

output "redis_access_key" {
  description = "The password in the redis-url entry of Key Vault."
  value       = azurerm_managed_redis.main.default_database[0].primary_access_key
  sensitive   = true
}

output "kafka_connection_string" {
  description = "The kafka-sasl-password entry of Key Vault; empty with kafka_mode = self-hosted."
  value       = var.kafka_mode == "eventhubs" ? azurerm_eventhub_namespace_authorization_rule.app[0].primary_connection_string : ""
  sensitive   = true
}

output "kafka_bootstrap" {
  description = "Event Hubs Kafka endpoint (SASL over TLS on 9093); empty with kafka_mode = self-hosted."
  value       = var.kafka_mode == "eventhubs" ? "${azurerm_eventhub_namespace.main[0].name}.servicebus.windows.net:9093" : ""
}

output "storage_account" {
  value = azurerm_storage_account.data.name
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "key_vault_secret_names" {
  description = "Create these entries in Key Vault; the chart syncs them into the runtime Secret."
  value       = local.secrets
}

output "workload_identity_client_id" {
  value = azurerm_user_assigned_identity.workloads.client_id
}

output "tenant_id" {
  value = data.azurerm_client_config.current.tenant_id
}

output "alb_subnet_cidr" {
  description = "For networkPolicy.loadBalancerCidrs in values-azure.yaml."
  value       = one(azurerm_subnet.alb.address_prefixes)
}

output "postgres_admin_password" {
  value     = random_password.postgres.result
  sensitive = true
}
