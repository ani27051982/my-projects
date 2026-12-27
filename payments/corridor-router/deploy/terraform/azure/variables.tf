# Author: Animesh Kumar Dubey
variable "subscription_id" {
  description = "Azure subscription to deploy into."
  type        = string
}

variable "location" {
  description = "Azure region, for example centralindia."
  type        = string
  default     = "centralindia"
}

variable "name" {
  description = "Prefix for every resource."
  type        = string
  default     = "corridor"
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

variable "core_vm_size" {
  description = "VM size for the CPU node pool."
  type        = string
  default     = "Standard_D4s_v5"
}

variable "redis_sku" {
  description = "Azure Managed Redis size: Balanced_B0 has 0.5 GB, Balanced_B1 has 1 GB."
  type        = string
  default     = "Balanced_B1"
}

variable "gpu_node_count" {
  description = "GPU nodes for vLLM. 0 keeps the pool empty and free until you need it."
  type        = number
  default     = 0
}

variable "high_availability" {
  description = "Zone-redundant PostgreSQL and a second copy of Redis."
  type        = bool
  default     = false
}
