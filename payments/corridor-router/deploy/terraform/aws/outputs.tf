# Author: Animesh Kumar Dubey
output "cluster_name" {
  value = module.eks.cluster_name
}

output "ecr_registry" {
  value = "${data.aws_caller_identity.current.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

output "rds_endpoint" {
  value = aws_db_instance.postgres.address
}

output "rds_master_secret_arn" {
  value = aws_db_instance.postgres.master_user_secret[0].secret_arn
}

output "redis_endpoint" {
  value = aws_elasticache_replication_group.redis.primary_endpoint_address
}

output "msk_bootstrap_brokers_tls" {
  value = aws_msk_cluster.kafka.bootstrap_brokers_tls
}

output "app_role_arn" {
  value = aws_iam_role.app.arn
}

output "app_secret_name" {
  value = aws_secretsmanager_secret.app.name
}

output "mlflow_bucket" {
  value = aws_s3_bucket.mlflow.bucket
}

output "redis_auth_token" {
  value     = random_password.redis.result
  sensitive = true
}
