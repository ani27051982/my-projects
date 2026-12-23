# Author: Animesh Kumar Dubey
# Defaults describe a small dev environment: zonal data stores, no GPU nodes.

variable "project_id" {
  description = "Google Cloud project to deploy into. No default, so nothing lands in the wrong project."
  type        = string
}

variable "region" {
  description = "Google Cloud region."
  type        = string
  default     = "us-central1"
}

variable "name" {
  description = "Prefix for every resource."
  type        = string
  default     = "crewops"
}

variable "environment" {
  description = "Environment name, such as dev or prod."
  type        = string
  default     = "dev"
}

variable "cpu_machine_type" {
  description = "Machine type of the CPU pool."
  type        = string
  default     = "e2-standard-4"
}

variable "gpu_node_count" {
  description = "GPU nodes (g2-standard-8, NVIDIA L4). 0 keeps the pool empty and free."
  type        = number
  default     = 0
}

variable "kafka_mode" {
  description = "managed for Managed Service for Apache Kafka, or self-hosted to run Redpanda in the cluster."
  type        = string
  default     = "managed"

  validation {
    condition     = contains(["managed", "self-hosted"], var.kafka_mode)
    error_message = "kafka_mode must be managed or self-hosted."
  }
}

variable "topics" {
  description = "Kafka topics, one per schema in contracts/events."
  type        = list(string)
  default = [
    "briefing.ready.v1", "delay.forecast.v1", "flight.status.v1", "network.snapshot.v1",
    "notam.parsed.v1", "notam.raw.v1", "recovery.options.v1", "recovery.requested.v1",
    "risk.items.v1", "roster.changed.v1", "rules.changed.v1", "wx.observation.v1",
  ]
}

variable "high_availability" {
  description = "Regional Cloud SQL and a Standard HA Memorystore (prod)."
  type        = bool
  default     = false
}

variable "namespace" {
  description = "Kubernetes namespace of the Helm release."
  type        = string
  default     = "crewops"
}

variable "service_account" {
  description = "Kubernetes service account the chart creates (the release name)."
  type        = string
  default     = "crewops"
}
