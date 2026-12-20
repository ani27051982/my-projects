# Author: Animesh Kumar Dubey
# Inputs. The defaults build a small, single-region development environment.

# --- Naming and placement -------------------------------------------------------------------

variable "project_id" {
  description = "Google Cloud project id that holds everything (required, no default)."
  type        = string
}

variable "project_name" {
  description = "Short name used in every resource name."
  type        = string
  default     = "commerce"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,15}$", var.project_name))
    error_message = "project_name must be 3-16 characters: lower-case letters, digits and hyphens, starting with a letter."
  }
}

variable "environment" {
  description = "Environment name, e.g. dev, staging or prod."
  type        = string
  default     = "dev"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,9}$", var.environment))
    error_message = "environment must be 2-10 lower-case letters or digits, starting with a letter."
  }
}

variable "region" {
  description = "Region for every regional resource. Check that it offers L4 GPUs and Managed Service for Apache Kafka."
  type        = string
  default     = "europe-west4"
}

variable "labels" {
  description = "Extra labels added to every resource that supports labels."
  type        = map(string)
  default     = {}
}

# --- Network --------------------------------------------------------------------------------

variable "subnet_cidr" {
  description = "Primary range of the GKE node subnet."
  type        = string
  default     = "10.60.0.0/20"
}

variable "pods_cidr" {
  description = "Secondary range for pods (VPC-native GKE)."
  type        = string
  default     = "10.64.0.0/14"
}

variable "services_cidr" {
  description = "Secondary range for Kubernetes services."
  type        = string
  default     = "10.68.0.0/20"
}

variable "psc_subnet_cidr" {
  description = "Subnet where Memorystore and Managed Kafka create their Private Service Connect endpoints."
  type        = string
  default     = "10.60.16.0/24"
}

variable "master_authorized_cidrs" {
  description = "CIDRs allowed to reach the GKE control plane. Empty allows any address; set your own IP range."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for cidr in var.master_authorized_cidrs : can(cidrhost(cidr, 0))])
    error_message = "Every entry of master_authorized_cidrs must be a valid CIDR."
  }
}

# --- GKE ------------------------------------------------------------------------------------

variable "release_channel" {
  description = "GKE release channel; GKE picks and upgrades the Kubernetes version."
  type        = string
  default     = "REGULAR"

  validation {
    condition     = contains(["RAPID", "REGULAR", "STABLE"], var.release_channel)
    error_message = "release_channel must be RAPID, REGULAR or STABLE."
  }
}

variable "system_machine_type" {
  description = "Machine type of the system/app node pool."
  type        = string
  default     = "e2-standard-4"
}

variable "system_node_min_count" {
  description = "Minimum nodes per zone in the system/app pool."
  type        = number
  default     = 1
}

variable "system_node_max_count" {
  description = "Maximum nodes per zone in the system/app pool."
  type        = number
  default     = 3

  validation {
    condition     = var.system_node_max_count >= var.system_node_min_count
    error_message = "system_node_max_count must be at least system_node_min_count."
  }
}

variable "node_zones" {
  description = "Zones for node pools. Empty uses all zones of the region (one node per zone per count)."
  type        = list(string)
  default     = []
}

variable "enable_gpu_pool" {
  description = "Create the GPU node pool for vLLM. Off by default: GPUs are expensive and need quota."
  type        = bool
  default     = false
}

variable "gpu_machine_type" {
  description = "GPU machine type. g2-standard-8 has one NVIDIA L4 (24 GB)."
  type        = string
  default     = "g2-standard-8"
}

variable "gpu_accelerator_type" {
  description = "GPU accelerator attached to each GPU node."
  type        = string
  default     = "nvidia-l4"
}

variable "gpu_zones" {
  description = "Zones that offer the GPU type, e.g. [\"europe-west4-a\"]. Empty uses node_zones."
  type        = list(string)
  default     = []
}

variable "gpu_node_max_count" {
  description = "Maximum GPU nodes per zone (the pool scales between 0 and this)."
  type        = number
  default     = 1

  validation {
    condition     = var.gpu_node_max_count >= 1
    error_message = "gpu_node_max_count must be at least 1."
  }
}

# --- Data services --------------------------------------------------------------------------

variable "postgres_version" {
  description = "Cloud SQL for PostgreSQL major version (16 or 17)."
  type        = string
  default     = "17"

  validation {
    condition     = contains(["16", "17"], var.postgres_version)
    error_message = "postgres_version must be 16 or 17."
  }
}

variable "db_tier" {
  description = "Cloud SQL machine tier (Enterprise edition), e.g. db-custom-2-7680."
  type        = string
  default     = "db-custom-1-3840"
}

variable "db_high_availability" {
  description = "REGIONAL (standby in a second zone) instead of ZONAL. Recommended for production."
  type        = bool
  default     = false
}

variable "valkey_node_type" {
  description = "Memorystore for Valkey node type."
  type        = string
  default     = "SHARED_CORE_NANO"
}

variable "kafka_vcpu_count" {
  description = "vCPUs of the Managed Kafka cluster (minimum 3)."
  type        = number
  default     = 3

  validation {
    condition     = var.kafka_vcpu_count >= 3
    error_message = "kafka_vcpu_count must be at least 3."
  }
}

variable "kafka_memory_gib" {
  description = "Memory of the Managed Kafka cluster in GiB (1-8 GiB per vCPU)."
  type        = number
  default     = 3
}

# --- Identity and the rest ------------------------------------------------------------------

variable "app_namespace" {
  description = "Kubernetes namespace of the Helm release; Workload Identity bindings use it."
  type        = string
  default     = "commerce"
}

variable "enable_vertex_ai_access" {
  description = "Let the agent-service identity call Gemini Enterprise Agent Platform (Vertex AI) models (managed LLM option)."
  type        = bool
  default     = false
}

variable "deletion_protection" {
  description = "Protect GKE, Cloud SQL and Memorystore from terraform destroy. Set true for anything you care about."
  type        = bool
  default     = false
}

variable "force_destroy" {
  description = "Let terraform destroy delete a non-empty artifact bucket. Keep false outside throwaway environments."
  type        = bool
  default     = false
}
