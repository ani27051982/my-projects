# Author: Animesh Kumar Dubey
output "cluster_name" {
  value = google_container_cluster.main.name
}

output "artifact_registry" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "cloudsql_private_ip" {
  value = google_sql_database_instance.postgres.private_ip_address
}

output "redis_host" {
  value = google_redis_instance.main.host
}

output "kafka_cluster" {
  value = google_managed_kafka_cluster.main.name
}

output "app_service_account_email" {
  value = google_service_account.app.email
}

output "app_secret_id" {
  value = google_secret_manager_secret.app.secret_id
}

output "mlflow_bucket" {
  value = google_storage_bucket.mlflow.name
}

output "postgres_password" {
  value     = random_password.postgres.result
  sensitive = true
}

output "redis_ca_certificates" {
  description = "Memorystore signs its own certificate, so the services need these to trust it."
  value       = join("\n", google_redis_instance.main.server_ca_certs[*].cert)
}

output "redis_auth_string" {
  value     = google_redis_instance.main.auth_string
  sensitive = true
}
