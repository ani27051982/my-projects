# Author: Animesh Kumar Dubey
# CrewOps on AWS: EKS with a CPU node group and a GPU node group that starts at zero, RDS for PostgreSQL 17,
# ElastiCache (Valkey), Amazon MSK with IAM auth (or Redpanda in the cluster), S3 for the lake and MLflow,
# ECR, Secrets Manager and an EKS Pod Identity role. MongoDB runs on MongoDB Atlas (see docs/cloud-aws.md):
# its connection string goes into the crewops/<environment>/mongo-url secret, and Atlas joins the VPC through PrivateLink.
# Checked in CI with fmt and validate only; nothing here has been applied.

locals {
  prefix = "${var.name}-${var.environment}"
  azs    = slice(data.aws_availability_zones.available.names, 0, 3)
  images = ["api-gateway", "crew-ops-api", "roster-service", "notification-service", "crewops-python", "ops-console", "crewops-mlflow"]

  # Entries of the runtime Secret the Helm chart reads through External Secrets (externalSecrets.keys in
  # values-aws.yaml; deploy/check_cloud.py compares the two).
  secrets = ["postgres-dsn", "mongo-url", "redis-url", "service-token", "db-password", "roster-client-secret"]

  # The release's service account, and the one crew-ops-api gets of its own with workloadIdentity.enabled.
  service_accounts = [var.service_account, "${var.service_account}-crew-ops-api"]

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
    cpu = {
      instance_types = var.cpu_instance_types
      min_size       = 2
      max_size       = 8
      desired_size   = var.cpu_node_count
      labels         = { workload = "cpu" }
    }

    # Spot capacity for Ray training and Airflow tasks.
    batch = {
      instance_types = ["m7i.2xlarge", "m6i.2xlarge"]
      capacity_type  = "SPOT"
      min_size       = 0
      max_size       = 4
      desired_size   = 0
      labels         = { workload = "batch" }
    }

    gpu = {
      ami_type       = "AL2023_x86_64_NVIDIA"
      instance_types = ["g6.xlarge"]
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
  name                 = "${var.name}/${each.value}"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
  }
}

# ---------------------------------------------------------------- data stores
resource "aws_security_group" "data" {
  name        = "${local.prefix}-data"
  description = "PostgreSQL, cache and Kafka, reachable only from the EKS nodes"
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

# Not a password managed by RDS: that one changes every seven days, and the pods read theirs only at the start.
resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "aws_db_instance" "postgres" {
  identifier                          = local.prefix
  engine                              = "postgres"
  engine_version                      = "17"
  instance_class                      = var.db_instance_class
  allocated_storage                   = 50
  max_allocated_storage               = 300
  storage_type                        = "gp3"
  storage_encrypted                   = true
  db_name                             = "crewops"
  username                            = "crewops"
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

resource "random_password" "cache" {
  length  = 32
  special = false
}

resource "aws_elasticache_subnet_group" "cache" {
  name       = "${local.prefix}-cache"
  subnet_ids = module.vpc.private_subnets
}

# Risk board, duty totals, parsed NOTAMs, idempotency keys and solve locks. Never the only copy of anything.
resource "aws_elasticache_replication_group" "cache" {
  replication_group_id       = local.prefix
  description                = "CrewOps cache: risk board, duty totals, NOTAMs, idempotency keys, solve locks"
  engine                     = "valkey"
  engine_version             = "8.0"
  node_type                  = var.cache_node_type
  num_cache_clusters         = var.high_availability ? 2 : 1
  automatic_failover_enabled = var.high_availability
  multi_az_enabled           = var.high_availability
  port                       = 6379
  subnet_group_name          = aws_elasticache_subnet_group.cache.name
  security_group_ids         = [aws_security_group.data.id]
  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  auth_token                 = random_password.cache.result
}

# ---------------------------------------------------------------- Kafka
# With kafka_mode = "self-hosted", install the Redpanda Helm chart in the cluster instead (docs/cloud-aws.md).
resource "aws_msk_cluster" "kafka" {
  count                  = var.kafka_mode == "msk" ? 1 : 0
  cluster_name           = local.prefix
  kafka_version          = "3.8.x"
  number_of_broker_nodes = var.high_availability ? 3 : 2

  broker_node_group_info {
    instance_type   = "kafka.m7g.large"
    client_subnets  = var.high_availability ? module.vpc.private_subnets : slice(module.vpc.private_subnets, 0, 2)
    security_groups = [aws_security_group.data.id]

    storage_info {
      ebs_storage_info {
        volume_size = 100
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
    sasl {
      iam = true
    }
  }
}

# ---------------------------------------------------------------- object storage
resource "aws_s3_bucket" "data" {
  for_each      = toset(["lake", "mlflow"])
  bucket_prefix = "${local.prefix}-${each.value}-"
}

resource "aws_s3_bucket_versioning" "data" {
  for_each = aws_s3_bucket.data
  bucket   = each.value.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  for_each = aws_s3_bucket.data
  bucket   = each.value.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "data" {
  for_each                = aws_s3_bucket.data
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Raw downloads move to cheaper storage after a month; curated data and snapshots stay.
resource "aws_s3_bucket_lifecycle_configuration" "lake" {
  bucket = aws_s3_bucket.data["lake"].id

  rule {
    id     = "raw-to-infrequent-access"
    status = "Enabled"

    filter {
      prefix = "raw/"
    }

    transition {
      days          = 30
      storage_class = "STANDARD_IA"
    }
  }
}

# ---------------------------------------------------------------- secrets
# Empty entries: values are set by hand or by a pipeline. External Secrets copies them into the runtime Secret.
# The state holds the passwords of PostgreSQL and the cache that Terraform makes, so keep it private and encrypted.
resource "aws_secretsmanager_secret" "runtime" {
  for_each    = toset(local.secrets)
  name        = "${var.name}/${var.environment}/${each.value}"
  description = "CrewOps runtime secret ${each.value}"
}

# ---------------------------------------------------------------- pod identity
data "aws_iam_policy_document" "pods_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "workloads" {
  statement {
    sid       = "ReadRuntimeSecrets"
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
    resources = [for s in aws_secretsmanager_secret.runtime : s.arn]
  }

  statement {
    sid       = "LakeAndModels"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"]
    resources = flatten([for b in aws_s3_bucket.data : [b.arn, "${b.arn}/*"]])
  }

  statement {
    sid       = "KafkaIam"
    actions   = ["kafka-cluster:Connect", "kafka-cluster:DescribeCluster", "kafka-cluster:*Topic*", "kafka-cluster:ReadData", "kafka-cluster:WriteData", "kafka-cluster:WriteDataIdempotently", "kafka-cluster:*Group*"]
    resources = ["arn:aws:kafka:${var.region}:${data.aws_caller_identity.current.account_id}:*/${local.prefix}/*"]
  }
}

resource "aws_iam_role" "workloads" {
  name               = "${local.prefix}-workloads"
  assume_role_policy = data.aws_iam_policy_document.pods_assume.json
}

resource "aws_iam_role_policy" "workloads" {
  name   = "secrets-lake-kafka"
  role   = aws_iam_role.workloads.id
  policy = data.aws_iam_policy_document.workloads.json
}

resource "aws_eks_pod_identity_association" "workloads" {
  for_each        = toset(local.service_accounts)
  cluster_name    = module.eks.cluster_name
  namespace       = var.namespace
  service_account = each.value
  role_arn        = aws_iam_role.workloads.arn
}
