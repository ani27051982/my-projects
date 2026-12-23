# Author: Animesh Kumar Dubey
# Values for deploy/helm/crewops/values-aws.yaml.

output "cluster_name" {
  value = module.eks.cluster_name
}

output "ecr_registry" {
  value = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com/${var.name}"
}

output "postgres_endpoint" {
  value = aws_db_instance.postgres.address
}

output "postgres_master_secret_arn" {
  value = aws_db_instance.postgres.master_user_secret[0].secret_arn
}

output "cache_endpoint" {
  value = aws_elasticache_replication_group.cache.primary_endpoint_address
}

output "kafka_bootstrap_brokers_iam" {
  description = "Empty with kafka_mode = self-hosted."
  value       = var.kafka_mode == "msk" ? aws_msk_cluster.kafka[0].bootstrap_brokers_sasl_iam : ""
}

output "lake_bucket" {
  value = aws_s3_bucket.data["lake"].bucket
}

output "mlflow_bucket" {
  value = aws_s3_bucket.data["mlflow"].bucket
}

output "runtime_secret_names" {
  value = { for k, s in aws_secretsmanager_secret.runtime : k => s.name }
}

output "workload_role_arn" {
  value = aws_iam_role.workloads.arn
}

output "vpc_cidr" {
  description = "For networkPolicy.loadBalancerCidrs in values-aws.yaml."
  value       = var.vpc_cidr
}

output "cache_auth_token" {
  value     = random_password.cache.result
  sensitive = true
}
