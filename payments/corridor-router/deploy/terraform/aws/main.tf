# Author: Animesh Kumar Dubey
# Corridor Router on AWS: EKS with CPU and GPU node groups, RDS PostgreSQL, ElastiCache Redis,
# Amazon MSK, ECR, Secrets Manager, an S3 bucket for MLflow artifacts and an IRSA role.

locals {
  prefix = "${var.name}-${var.environment}"
  azs    = slice(data.aws_availability_zones.available.names, 0, 3)
  images = ["corridor-gateway", "corridor-payout-api", "corridor-route-policy", "corridor-feature-server", "corridor-trainer"]

  tags = {
    project     = var.name
    environment = var.environment
    managed-by  = "terraform"
  }
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_caller_identity" "current" {}

# ---------------------------------------------------------------- network
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.16"

  name                   = local.prefix
  cidr                   = var.vpc_cidr
  azs                    = local.azs
  private_subnets        = [for i in range(3) : cidrsubnet(var.vpc_cidr, 4, i)]
  public_subnets         = [for i in range(3) : cidrsubnet(var.vpc_cidr, 8, 48 + i)]
  database_subnets       = [for i in range(3) : cidrsubnet(var.vpc_cidr, 8, 64 + i)]
  enable_nat_gateway     = true
  single_nat_gateway     = !var.high_availability
  one_nat_gateway_per_az = var.high_availability

  public_subnet_tags  = { "kubernetes.io/role/elb" = 1 }
  private_subnet_tags = { "kubernetes.io/role/internal-elb" = 1 }
}

# ---------------------------------------------------------------- kubernetes
module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.31"

  cluster_name                             = local.prefix
  cluster_version                          = var.kubernetes_version
  vpc_id                                   = module.vpc.vpc_id
  subnet_ids                               = module.vpc.private_subnets
  cluster_endpoint_public_access           = true
  enable_irsa                              = true
  enable_cluster_creator_admin_permissions = true

  cluster_addons = {
    coredns                = {}
    kube-proxy             = {}
    eks-pod-identity-agent = {}
    metrics-server         = {} # the chart's autoscaling reads CPU use from it

    vpc-cni = {
      # The VPC CNI enforces Kubernetes NetworkPolicy objects when this is on.
      configuration_values = jsonencode({ enableNetworkPolicy = "true" })
    }
  }

  # The add-on's metrics-server listens on 10251, which version 20 of this module does not open.
  node_security_group_additional_rules = {
    ingress_cluster_metrics_server = {
      description                   = "Cluster API to metrics-server"
      protocol                      = "tcp"
      from_port                     = 10251
      to_port                       = 10251
      type                          = "ingress"
      source_cluster_security_group = true
    }
  }

  eks_managed_node_groups = {
    core = {
      instance_types = var.core_instance_types
      min_size       = 2
      max_size       = 6
      desired_size   = 3
      labels         = { workload = "core" }
    }

    gpu = {
      ami_type       = "AL2023_x86_64_NVIDIA"
      instance_types = ["g5.xlarge"]
      min_size       = 0
      max_size       = 2
      desired_size   = var.gpu_node_count
      labels         = { workload = "gpu" }

      taints = {
        gpu = {
          key    = "nvidia.com/gpu"
          value  = "true"
          effect = "NO_SCHEDULE"
        }
      }
    }
  }
}

# ---------------------------------------------------------------- images
resource "aws_ecr_repository" "images" {
  for_each             = toset(local.images)
  name                 = each.value
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
  }
}

# ---------------------------------------------------------------- PostgreSQL
resource "aws_security_group" "data" {
  name        = "${local.prefix}-data"
  description = "PostgreSQL, Redis and Kafka, reachable only from the EKS nodes"
  vpc_id      = module.vpc.vpc_id

  ingress {
    description     = "From EKS nodes"
    from_port       = 0
    to_port         = 65535
    protocol        = "tcp"
    security_groups = [module.eks.node_security_group_id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = [var.vpc_cidr]
  }
}

# Not a password managed by RDS: that one changes every seven days, and the payout API reads its
# password only when a pod starts.
resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "aws_db_instance" "postgres" {
  identifier                          = local.prefix
  engine                              = "postgres"
  engine_version                      = "16"
  instance_class                      = var.db_instance_class
  allocated_storage                   = 50
  max_allocated_storage               = 200
  storage_encrypted                   = true
  db_name                             = "corridor"
  username                            = "corridor"
  password                            = random_password.postgres.result
  multi_az                            = var.high_availability
  db_subnet_group_name                = module.vpc.database_subnet_group_name
  vpc_security_group_ids              = [aws_security_group.data.id]
  backup_retention_period             = 7
  deletion_protection                 = var.environment == "prod"
  skip_final_snapshot                 = var.environment != "prod"
  final_snapshot_identifier           = "${local.prefix}-final"
  performance_insights_enabled        = true
  auto_minor_version_upgrade          = true
  copy_tags_to_snapshot               = true
  iam_database_authentication_enabled = true
}

# ---------------------------------------------------------------- Redis (Feast online store)
resource "random_password" "redis" {
  length  = 32
  special = false
}

resource "aws_elasticache_subnet_group" "redis" {
  name       = "${local.prefix}-redis"
  subnet_ids = module.vpc.private_subnets
}

resource "aws_elasticache_replication_group" "redis" {
  replication_group_id       = local.prefix
  description                = "Feast online store for shared route health"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = "cache.t4g.small"
  num_cache_clusters         = var.high_availability ? 2 : 1
  automatic_failover_enabled = var.high_availability
  multi_az_enabled           = var.high_availability
  port                       = 6379
  subnet_group_name          = aws_elasticache_subnet_group.redis.name
  security_group_ids         = [aws_security_group.data.id]
  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  auth_token                 = random_password.redis.result
}

# ---------------------------------------------------------------- Kafka
# Amazon MSK creates no topics by itself. With this the first message creates its topic, as in the
# local stack; everything else keeps Amazon's defaults.
resource "aws_msk_configuration" "kafka" {
  name              = local.prefix
  server_properties = <<-EOT
    auto.create.topics.enable=true
    num.partitions=4
  EOT
}

resource "aws_msk_cluster" "kafka" {
  cluster_name           = local.prefix
  kafka_version          = "3.9.x"
  number_of_broker_nodes = var.high_availability ? 3 : 2

  configuration_info {
    arn      = aws_msk_configuration.kafka.arn
    revision = aws_msk_configuration.kafka.latest_revision
  }

  broker_node_group_info {
    instance_type   = "kafka.t3.small"
    client_subnets  = var.high_availability ? module.vpc.private_subnets : slice(module.vpc.private_subnets, 0, 2)
    security_groups = [aws_security_group.data.id]

    storage_info {
      ebs_storage_info {
        volume_size = 50
      }
    }
  }

  encryption_info {
    encryption_in_transit {
      client_broker = "TLS"
      in_cluster    = true
    }
  }

  client_authentication {
    # TLS inside the VPC, limited by the security group. Switch to IAM auth to harden.
    unauthenticated = true
  }
}

# ---------------------------------------------------------------- secrets and identity
resource "aws_secretsmanager_secret" "app" {
  name        = "${local.prefix}/app"
  description = "Partner keys, service client secret, webhook secret and the Redis connection string"
}

resource "aws_s3_bucket" "mlflow" {
  bucket_prefix = "${local.prefix}-mlflow-"
}

resource "aws_s3_bucket_versioning" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "mlflow" {
  bucket                  = aws_s3_bucket.mlflow.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_iam_policy_document" "app_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [module.eks.oidc_provider_arn]
    }

    condition {
      test     = "StringLike"
      variable = "${module.eks.oidc_provider}:sub"
      values   = ["system:serviceaccount:corridor:corridor-router"]
    }
  }
}

data "aws_iam_policy_document" "app" {
  statement {
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
    resources = [aws_secretsmanager_secret.app.arn]
  }

  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
    resources = [aws_s3_bucket.mlflow.arn, "${aws_s3_bucket.mlflow.arn}/*"]
  }
}

resource "aws_iam_role" "app" {
  name               = "${local.prefix}-app"
  assume_role_policy = data.aws_iam_policy_document.app_assume.json
}

resource "aws_iam_role_policy" "app" {
  name   = "secrets-and-models"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.app.json
}
