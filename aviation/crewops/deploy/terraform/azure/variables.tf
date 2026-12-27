# Author: Animesh Kumar Dubey
# Defaults describe a small dev environment: zonal data stores, no GPU nodes.

variable "subscription_id" {
  description = "Azure subscription to deploy into. No default, so nothing lands in the wrong subscription."
  type        = string
}

variable "location" {
  description = "Azure region."
  type        = string
  default     = "eastus"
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

variable "kubernetes_version" {
  description = "AKS Kubernetes version."
  type        = string
  default     = "1.36"
}

variable "cpu_vm_size" {
  description = "VM size of the CPU pool."
  type        = string
  default     = "Standard_D4s_v5"
}

variable "redis_sku" {
  description = "Azure Managed Redis size: Balanced_B0 has 0.5 GB, Balanced_B1 has 1 GB."
  type        = string
  default     = "Balanced_B0"
}

variable "gpu_node_count" {
  description = "GPU nodes (Standard_NC4as_T4_v3, NVIDIA T4). 0 keeps the pool empty and free."
  type        = number
  default     = 0
}

variable "kafka_mode" {
  description = "eventhubs for the Event Hubs Kafka endpoint, or self-hosted to run Redpanda in the cluster."
  type        = string
  default     = "eventhubs"

  validation {
    condition     = contains(["eventhubs", "self-hosted"], var.kafka_mode)
    error_message = "kafka_mode must be eventhubs or self-hosted."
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
  description = "Zone-redundant PostgreSQL and a cache with a replica (prod). It changes no sizes or node counts."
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
