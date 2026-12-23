# Author: Animesh Kumar Dubey
# GKE Standard (not Autopilot, so the GPU pool is explicit): private nodes, Dataplane V2
# (enforces NetworkPolicy), Workload Identity, Managed Service for Prometheus, a system/app pool
# and an optional GPU pool.

resource "google_service_account" "nodes" {
  account_id   = "${local.name}-nodes"
  display_name = "GKE nodes of ${local.name}"
}

# Minimal node permissions: logs, metrics and image pulls.
resource "google_project_iam_member" "nodes" {
  for_each = toset([
    "roles/artifactregistry.reader",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/monitoring.viewer",
    "roles/stackdriver.resourceMetadata.writer",
  ])

  project = var.project_id
  role    = each.key
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

resource "google_container_cluster" "this" {
  name     = local.name
  location = var.region

  # No default node pool: the pools below are managed as separate resources.
  # (Omitting initial_node_count and node_config skips the default pool.)

  network           = google_compute_network.this.id
  subnetwork        = google_compute_subnetwork.gke.id
  networking_mode   = "VPC_NATIVE"
  datapath_provider = "ADVANCED_DATAPATH"

  # The public address is a Gateway of the Kubernetes Gateway API.
  gateway_api_config {
    channel = "CHANNEL_STANDARD"
  }

  ip_allocation_policy {
    cluster_secondary_range_name  = "pods"
    services_secondary_range_name = "services"
  }

  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
  }

  dynamic "master_authorized_networks_config" {
    for_each = length(var.master_authorized_cidrs) > 0 ? [1] : []

    content {
      dynamic "cidr_blocks" {
        for_each = var.master_authorized_cidrs

        content {
          cidr_block   = cidr_blocks.value
          display_name = "authorized-${cidr_blocks.key}"
        }
      }
    }
  }

  release_channel {
    channel = var.release_channel
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]

    managed_prometheus {
      enabled = true
    }
  }

  # Production: true (the default), so terraform destroy cannot delete the cluster.
  deletion_protection = var.deletion_protection

  depends_on = [google_project_service.this]
}

resource "google_container_node_pool" "system" {
  name           = "system"
  cluster        = google_container_cluster.this.id
  location       = var.region
  node_locations = length(var.node_zones) > 0 ? var.node_zones : null

  autoscaling {
    min_node_count = var.system_node_min_count
    max_node_count = var.system_node_max_count
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = var.system_machine_type
    disk_size_gb    = 100
    disk_type       = "pd-balanced"
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    labels = {
      "commerce.io/pool" = "system"
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    shielded_instance_config {
      enable_secure_boot = true
    }
  }
}

# GPU pool for vLLM, created only when enable_gpu_pool = true. GKE installs the NVIDIA driver
# (gpu_driver_installation_config) and the device plugin, and taints GPU nodes with
# nvidia.com/gpu=present:NoSchedule itself; the chart's vLLM toleration (key nvidia.com/gpu,
# operator Exists) matches it.
resource "google_container_node_pool" "gpu" {
  count = var.enable_gpu_pool ? 1 : 0

  name     = "gpu"
  cluster  = google_container_cluster.this.id
  location = var.region
  node_locations = length(var.gpu_zones) > 0 ? var.gpu_zones : (
    length(var.node_zones) > 0 ? var.node_zones : null
  )

  autoscaling {
    min_node_count = 0
    max_node_count = var.gpu_node_max_count
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    machine_type    = var.gpu_machine_type
    disk_size_gb    = 200
    disk_type       = "pd-balanced"
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    guest_accelerator {
      type  = var.gpu_accelerator_type
      count = 1

      gpu_driver_installation_config {
        gpu_driver_version = "LATEST"
      }
    }

    labels = {
      "commerce.io/pool" = "gpu"
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }

    shielded_instance_config {
      enable_secure_boot = true
    }
  }
}
