# Author: Animesh Kumar Dubey
# Cloud Storage bucket for MLflow artifacts. Private, uniform access, versioned.

resource "google_storage_bucket" "mlflow" {
  name                        = "${var.project_id}-${local.name}-mlflow"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.force_destroy

  versioning {
    enabled = true
  }

  # Keep only the 3 newest noncurrent versions of each object.
  lifecycle_rule {
    condition {
      num_newer_versions = 3
      with_state         = "ARCHIVED"
    }
    action {
      type = "Delete"
    }
  }
}
