# Author: Animesh Kumar Dubey
# CrewOps on Google Cloud: GKE Standard (Dataplane V2) with a CPU pool and a GPU pool that starts at zero,
# Cloud SQL for PostgreSQL 17, Memorystore for Redis, Managed Service for Apache Kafka (or Redpanda in the
# cluster), Cloud Storage for the lake and MLflow, Artifact Registry, Secret Manager and Workload Identity.
# MongoDB runs on MongoDB Atlas on Google Cloud (see docs/cloud-gcp.md); Firestore with MongoDB compatibility
# is the Google-native option, with the caveats noted there. Its connection string goes into the mongo-url
# secret. Checked in CI with fmt and validate only; nothing here has been applied.

locals {
  prefix = "${var.name}-${var.environment}"

  # Secret Manager entries the Helm chart reads through External Secrets (values are set outside Terraform). The same
  # names, with the prefix, stand in values-gcp.yaml; deploy/check_cloud.py compares the two.
  secrets = [
    "postgres-dsn", "mongo-url", "redis-url", "service-token", "db-password", "roster-client-secret",
    "kafka-sasl-password",
  ]

  # The release's service account, and the one crew-ops-api gets of its own with workloadIdentity.enabled.
  service_accounts = [var.service_account, "${var.service_account}-crew-ops-api"]

  labels = {
    project     = var.name
    environment = var.environment
    managed-by  = "terraform"
  }
}

resource "google_project_service" "apis" {
  for_each = toset([
    "container.googleapis.com",
    "sqladmin.googleapis.com",
    "redis.googleapis.com",
    "managedkafka.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "servicenetworking.googleapis.com",
  ])
  service            = each.value
  disable_on_destroy = false
}

# ---------------------------------------------------------------- network
resource "google_compute_network" "main" {
  name                    = local.prefix
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "gke" {
  name                     = "${local.prefix}-gke"
  network                  = google_compute_network.main.id
  region                   = var.region
  ip_cidr_range            = "10.40.0.0/20"
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "pods"
    ip_cidr_range = "10.44.0.0/14"
  }

  secondary_ip_range {
    range_name    = "services"
    ip_cidr_range = "10.48.0.0/20"
  }
}

resource "google_compute_router" "main" {
  name    = local.prefix
  network = google_compute_network.main.id
  region  = var.region
}

resource "google_compute_router_nat" "main" {
  name                               = local.prefix
  router                             = google_compute_router.main.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
}

resource "google_compute_global_address" "private_services" {
  name          = "${local.prefix}-private-services"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 20
  network       = google_compute_network.main.id
}

resource "google_service_networking_connection" "private_services" {
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_services.name]
  depends_on              = [google_project_service.apis]
}

# The console's public address, named in values-gcp.yaml.
resource "google_compute_global_address" "ingress" {
  name = "${var.name}-ip"
}

# ---------------------------------------------------------------- kubernetes
resource "google_container_cluster" "main" {
  name                     = local.prefix
  location                 = var.region
  network                  = google_compute_network.main.id
  subnetwork               = google_compute_subnetwork.gke.id
  remove_default_node_pool = true
  initial_node_count       = 1
  datapath_provider        = "ADVANCED_DATAPATH" # Dataplane V2 enforces NetworkPolicy
  deletion_protection      = var.environment == "prod"
  resource_labels          = local.labels

  ip_allocation_policy {
    cluster_secondary_range_name  = "pods"
    services_secondary_range_name = "services"
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
    master_ipv4_cidr_block  = "172.16.0.32/28"
  }

  gateway_api_config {
    channel = "CHANNEL_STANDARD"
  }

  release_channel {
    channel = "REGULAR"
  }

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "nodes" {
  account_id   = "${var.name}-nodes"
  display_name = "CrewOps GKE nodes"
}

resource "google_project_iam_member" "nodes" {
  for_each = toset([
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/artifactregistry.reader",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

resource "google_container_node_pool" "cpu" {
  name     = "cpu"
  cluster  = google_container_cluster.main.id
  location = var.region

  autoscaling {
    min_node_count = 1
    max_node_count = 4
  }

  node_config {
    machine_type    = var.cpu_machine_type
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    labels          = { workload = "cpu" }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    shielded_instance_config {
      enable_secure_boot = true
    }
  }
}

resource "google_container_node_pool" "gpu" {
  name       = "gpu"
  cluster    = google_container_cluster.main.id
  location   = var.region
  node_count = var.gpu_node_count

  autoscaling {
    min_node_count = 0
    max_node_count = 1
  }

  node_config {
    machine_type    = "g2-standard-8"
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    labels          = { workload = "gpu" }

    guest_accelerator {
      type  = "nvidia-l4"
      count = 1

      gpu_driver_installation_config {
        gpu_driver_version = "LATEST"
      }
    }

    taint {
      key    = "nvidia.com/gpu"
      value  = "true"
      effect = "NO_SCHEDULE"
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }
}

# ---------------------------------------------------------------- images
resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = var.name
  format        = "DOCKER"
  labels        = local.labels
  depends_on    = [google_project_service.apis]
}

# ---------------------------------------------------------------- PostgreSQL
resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "google_sql_database_instance" "postgres" {
  name                = local.prefix
  region              = var.region
  database_version    = "POSTGRES_17"
  deletion_protection = var.environment == "prod"

  settings {
    tier              = "db-custom-2-7680"
    edition           = "ENTERPRISE"
    availability_type = var.high_availability ? "REGIONAL" : "ZONAL"
    user_labels       = local.labels

    ip_configuration {
      ipv4_enabled    = false
      private_network = google_compute_network.main.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }
  }

  depends_on = [google_service_networking_connection.private_services]
}

resource "google_sql_database" "crewops" {
  name     = "crewops"
  instance = google_sql_database_instance.postgres.name
}

resource "google_sql_user" "crewops" {
  name     = "crewops"
  instance = google_sql_database_instance.postgres.name
  password = random_password.postgres.result
}

# ---------------------------------------------------------------- cache
resource "google_redis_instance" "main" {
  name                    = local.prefix
  region                  = var.region
  tier                    = var.high_availability ? "STANDARD_HA" : "BASIC"
  memory_size_gb          = 1
  redis_version           = "REDIS_7_2"
  authorized_network      = google_compute_network.main.id
  connect_mode            = "PRIVATE_SERVICE_ACCESS"
  auth_enabled            = true
  transit_encryption_mode = "SERVER_AUTHENTICATION"
  labels                  = local.labels
  depends_on              = [google_service_networking_connection.private_services]
}

# ---------------------------------------------------------------- Kafka
resource "google_managed_kafka_cluster" "main" {
  provider   = google-beta
  count      = var.kafka_mode == "managed" ? 1 : 0
  cluster_id = local.prefix
  location   = var.region
  labels     = local.labels

  capacity_config {
    vcpu_count   = 3
    memory_bytes = 3221225472
  }

  gcp_config {
    access_config {
      network_configs {
        subnet = google_compute_subnetwork.gke.id
      }
    }
  }

  depends_on = [google_project_service.apis]
}

resource "google_managed_kafka_topic" "topics" {
  provider           = google-beta
  for_each           = var.kafka_mode == "managed" ? toset(concat(var.topics, [for t in var.topics : "${t}.dlq"])) : toset([])
  topic_id           = each.value
  cluster            = google_managed_kafka_cluster.main[0].cluster_id
  location           = var.region
  partition_count    = 3
  replication_factor = 3

  configs = {
    # Seven days, but every roster change: risk-engine and recovery-solver build their roster copy from all of them.
    "retention.ms" = each.value == "roster.changed.v1" ? "-1" : "604800000"
  }
}

# ---------------------------------------------------------------- object storage
resource "google_storage_bucket" "data" {
  for_each                    = toset(["lake", "mlflow"])
  name                        = "${var.project_id}-${local.prefix}-${each.value}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = local.labels

  versioning {
    enabled = true
  }
}

# ---------------------------------------------------------------- secrets and identity
resource "google_secret_manager_secret" "runtime" {
  for_each  = toset(local.secrets)
  secret_id = "${local.prefix}-${each.value}"
  labels    = local.labels

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_service_account" "workloads" {
  account_id   = "${var.name}-workload"
  display_name = "CrewOps workloads"
}

resource "google_service_account_iam_member" "workload_identity" {
  for_each           = toset(local.service_accounts)
  service_account_id = google_service_account.workloads.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[${var.namespace}/${each.value}]"
}

resource "google_secret_manager_secret_iam_member" "workloads" {
  for_each  = google_secret_manager_secret.runtime
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.workloads.email}"
}

resource "google_project_iam_member" "workloads_kafka" {
  project = var.project_id
  role    = "roles/managedkafka.client"
  member  = "serviceAccount:${google_service_account.workloads.email}"
}

resource "google_storage_bucket_iam_member" "workloads" {
  for_each = google_storage_bucket.data
  bucket   = each.value.name
  role     = "roles/storage.objectUser"
  member   = "serviceAccount:${google_service_account.workloads.email}"
}
