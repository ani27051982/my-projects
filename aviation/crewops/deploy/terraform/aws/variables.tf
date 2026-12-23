# Author: Animesh Kumar Dubey
# Defaults describe a small dev environment: one NAT gateway, single-AZ data stores, no GPU nodes.

variable "region" {
  description = "AWS region. us-east-1 sits next to the US flight and weather data."
  type        = string
  default     = "us-east-1"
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

variable "vpc_cidr" {
  description = "Address range of the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.33"
}

variable "cpu_instance_types" {
  description = "Instance types for the CPU node group (Java, Python and the console)."
  type        = list(string)
  default     = ["m7i.xlarge"]
}

variable "cpu_node_count" {
  description = "Desired CPU nodes; the group scales between 2 and 8."
  type        = number
  default     = 3
}

variable "gpu_node_count" {
  description = "GPU nodes (g6.xlarge, NVIDIA L4) for vLLM or the GPU forecaster. 0 keeps the group empty and free."
  type        = number
  default     = 0
}

variable "db_instance_class" {
  description = "RDS for PostgreSQL instance class."
  type        = string
  default     = "db.t4g.medium"
}

variable "cache_node_type" {
  description = "ElastiCache node type."
  type        = string
  default     = "cache.t4g.small"
}

variable "kafka_mode" {
  description = "msk for Amazon MSK with IAM auth, or self-hosted to run Redpanda in the cluster with its Helm chart."
  type        = string
  default     = "msk"

  validation {
    condition     = contains(["msk", "self-hosted"], var.kafka_mode)
    error_message = "kafka_mode must be msk or self-hosted."
  }
}

variable "high_availability" {
  description = "Multi-AZ PostgreSQL and cache, three Kafka brokers and a NAT gateway per zone (prod)."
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
