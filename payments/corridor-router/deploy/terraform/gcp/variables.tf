# Author: Animesh Kumar Dubey
variable "project_id" {
  description = "Google Cloud project to deploy into."
  type        = string
}

variable "region" {
  description = "Region, for example asia-south1 (Mumbai)."
  type        = string
  default     = "asia-south1"
}

variable "name" {
  description = "Prefix for every resource."
  type        = string
  default     = "corridor-router"
}

variable "environment" {
  description = "Environment name, such as dev or prod."
  type        = string
  default     = "dev"
}

variable "core_machine_type" {
  description = "Machine type for the CPU node pool."
  type        = string
  default     = "e2-standard-4"
}

variable "gpu_node_count" {
  description = "GPU nodes for vLLM. 0 keeps the pool empty and free until you need it."
  type        = number
  default     = 0
}

variable "high_availability" {
  description = "Regional Cloud SQL and a Standard HA Memorystore instance."
  type        = bool
  default     = false
}
