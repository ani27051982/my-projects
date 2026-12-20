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
  default     = "1.31"
}

variable "core_vm_size" {
  description = "VM size for the CPU node pool."
  type        = string
  default     = "Standard_D4s_v5"
}

variable "gpu_node_count" {
  description = "GPU nodes for vLLM. 0 keeps the pool empty and free until you need it."
  type        = number
  default     = 0
}

variable "high_availability" {
  description = "Zone-redundant PostgreSQL and a Premium Redis cache."
  type        = bool
  default     = false
}
