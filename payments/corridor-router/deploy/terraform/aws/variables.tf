# Author: Animesh Kumar Dubey
variable "region" {
  description = "AWS region, for example ap-south-1 (Mumbai)."
  type        = string
  default     = "ap-south-1"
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

variable "vpc_cidr" {
  description = "Address range of the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.31"
}

variable "core_instance_types" {
  description = "Instance types for the CPU node group."
  type        = list(string)
  default     = ["m6i.large"]
}

variable "gpu_node_count" {
  description = "GPU nodes for vLLM. 0 keeps the group empty and free until you need it."
  type        = number
  default     = 0
}

variable "db_instance_class" {
  description = "RDS instance class."
  type        = string
  default     = "db.t4g.medium"
}

variable "high_availability" {
  description = "Multi-AZ database and Redis, and three Kafka brokers instead of two."
  type        = bool
  default     = false
}
