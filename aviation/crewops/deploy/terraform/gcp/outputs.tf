# Author: Animesh Kumar Dubey
# Values for deploy/helm/crewops/values-gcp.yaml.

output "cluster_name" {
  value = google_container_cluster.main.name
}

output "artifact_registry" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "postgres_private_ip" {
  value = google_sql_database_instance.postgres.private_ip_address
}

output "redis_host" {
  value = google_redis_instance.main.host
}

output "redis_port" {
  description = "6378: Memorystore's port with in-transit encryption."
  value       = google_redis_instance.main.port
}

output "redis_auth_string" {
  description = "The password in the redis-url secret."
  value       = google_redis_instance.main.auth_string
  sensitive   = true
}

output "redis_ca_certs" {
  description = "For config.redisCaCert in values-gcp.yaml: the instance's own certificate authorities (public, not secret)."
  value       = join("\n", google_redis_instance.main.server_ca_certs[*].cert)
}

output "kafka_cluster" {
  description = "Managed Kafka cluster id; empty with kafka_mode = self-hosted."
  value       = var.kafka_mode == "managed" ? google_managed_kafka_cluster.main[0].cluster_id : ""
}

output "buckets" {
  value = { for k, b in google_storage_bucket.data : k => b.url }
}

output "secret_ids" {
  value = { for k, s in google_secret_manager_secret.runtime : k => s.secret_id }
}

output "workload_service_account" {
  description = "For serviceAccount.annotations in values-gcp.yaml (iam.gke.io/gcp-service-account)."
  value       = google_service_account.workloads.email
}

output "ingress_ip_name" {
  value = google_compute_global_address.ingress.name
}

output "postgres_password" {
  value     = random_password.postgres.result
  sensitive = true
}
