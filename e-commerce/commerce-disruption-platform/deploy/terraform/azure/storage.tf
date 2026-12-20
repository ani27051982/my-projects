# Author: Animesh Kumar Dubey
# Storage account and private container for MLflow artifacts. Shared keys are disabled: MLflow
# reaches the container with its workload identity (Entra ID).

resource "azurerm_storage_account" "mlflow" {
  name                            = "st${local.flat_unique}"
  location                        = azurerm_resource_group.this.location
  resource_group_name             = azurerm_resource_group.this.name
  account_kind                    = "StorageV2"
  account_tier                    = "Standard"
  account_replication_type        = "LRS" # production: ZRS or GZRS
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  tags                            = local.tags

  blob_properties {
    versioning_enabled = true

    delete_retention_policy {
      days = 7
    }
  }
}

resource "azurerm_storage_container" "mlflow" {
  name                  = "mlflow"
  storage_account_id    = azurerm_storage_account.mlflow.id
  container_access_type = "private"
}
