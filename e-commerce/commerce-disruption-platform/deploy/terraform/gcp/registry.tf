# Author: Animesh Kumar Dubey
# One Artifact Registry Docker repository; images are <region>-docker.pkg.dev/<project>/<repo>/
# api-java, agent-service, frontend and mlflow.

resource "google_artifact_registry_repository" "this" {
  repository_id = var.project_name
  location      = var.region
  format        = "DOCKER"
  description   = "Commerce platform images"

  docker_config {
    immutable_tags = true
  }

  cleanup_policies {
    id     = "delete-untagged"
    action = "DELETE"

    condition {
      tag_state  = "UNTAGGED"
      older_than = "1209600s" # 14 days
    }
  }

  depends_on = [google_project_service.this]
}
