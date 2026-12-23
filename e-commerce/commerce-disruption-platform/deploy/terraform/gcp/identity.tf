# Author: Animesh Kumar Dubey
# Workload Identity: each Kubernetes service account impersonates one Google service account
# (annotation iam.gke.io/gcp-service-account on the Kubernetes service account).

locals {
  workloads = {
    # External Secrets Operator reads Secret Manager.
    external-secrets = {
      namespace       = "external-secrets"
      service_account = "external-secrets"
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
}

resource "google_service_account" "workload" {
  for_each = local.workloads

  # account_id: 6-30 characters, e.g. commerce-dev-api-java.
  account_id   = substr("${local.name}-${each.key}", 0, 30)
  display_name = "${each.key} (${local.name})"
}

resource "google_service_account_iam_member" "workload_identity" {
  for_each = local.workloads

  service_account_id = google_service_account.workload[each.key].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[${each.value.namespace}/${each.value.service_account}]"

  depends_on = [google_container_cluster.this]
}

# External Secrets: read only this environment's secrets.
resource "google_secret_manager_secret_iam_member" "external_secrets" {
  for_each = google_secret_manager_secret.this

  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.workload["external-secrets"].email}"
}

# API: produce and consume on the Managed Kafka cluster.
resource "google_project_iam_member" "api_kafka" {
  project = var.project_id
  role    = "roles/managedkafka.client"
  member  = "serviceAccount:${google_service_account.workload["api-java"].email}"
}

# The investigation worker runs as the agent service's account.
resource "google_project_iam_member" "agent_kafka" {
  project = var.project_id
  role    = "roles/managedkafka.client"
  member  = "serviceAccount:${google_service_account.workload["agent-service"].email}"
}

# MLflow writes artifacts; the agent service reads them.
resource "google_storage_bucket_iam_member" "mlflow" {
  bucket = google_storage_bucket.mlflow.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.workload["mlflow"].email}"
}

resource "google_storage_bucket_iam_member" "agent" {
  bucket = google_storage_bucket.mlflow.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.workload["agent-service"].email}"
}

# Optional managed LLM: Gemini Enterprise Agent Platform (formerly Vertex AI) models.
resource "google_project_iam_member" "agent_vertex" {
  count = var.enable_vertex_ai_access ? 1 : 0

  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.workload["agent-service"].email}"
}
