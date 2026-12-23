# Author: Animesh Kumar Dubey
# Secret Manager. Generated values go straight into Secret Manager; the OpenAI key secret is
# created without a version, and the owner adds the value later (never in Terraform).
# External Secrets Operator copies the secrets into the Kubernetes Secret the chart reads.

resource "random_password" "service_client" {
  length  = 48
  special = false
}

resource "random_password" "keycloak_admin" {
  length  = 24
  special = false
}

locals {
  generated_secrets = {
    "database-password"       = random_password.db.result
    "service-client-secret"   = random_password.service_client.result
    "keycloak-admin-password" = random_password.keycloak_admin.result
  }

  owner_secrets = ["openai-api-key"]

  secret_names = toset(concat(keys(local.generated_secrets), local.owner_secrets))
}

resource "google_secret_manager_secret" "this" {
  for_each = local.secret_names

  # e.g. commerce-dev-database-password
  secret_id = "${local.name}-${each.key}"

  replication {
    auto {}
  }

  depends_on = [google_project_service.this]
}

resource "google_secret_manager_secret_version" "generated" {
  for_each = toset(keys(local.generated_secrets))

  secret      = google_secret_manager_secret.this[each.key].id
  secret_data = local.generated_secrets[each.key]
}
