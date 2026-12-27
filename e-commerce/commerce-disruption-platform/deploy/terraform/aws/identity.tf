# Author: Animesh Kumar Dubey
# EKS Pod Identity: one IAM role per Kubernetes service account. A pod gets AWS credentials only
# through its service account, so no access keys exist anywhere.
#
#   kube-system/aws-load-balancer-controller -> manage the ALB of the public Gateway
#   external-secrets/external-secrets         -> read this environment's Secrets Manager secrets
#   <app_namespace>/commerce-api              -> MSK (IAM auth)
#   <app_namespace>/commerce-agent            -> MSK, read MLflow artifacts; optionally call Bedrock
#   <app_namespace>/commerce-mlflow           -> read/write the MLflow artifact bucket

module "pod_identity_lb_controller" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.12"

  name                            = "${local.name}-aws-lbc"
  attach_aws_lb_controller_policy = true

  associations = {
    this = {
      cluster_name    = module.eks.cluster_name
      namespace       = "kube-system"
      service_account = "aws-load-balancer-controller"
    }
  }
}

module "pod_identity_external_secrets" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.12"

  name                                  = "${local.name}-external-secrets"
  attach_external_secrets_policy        = true
  external_secrets_secrets_manager_arns = [for secret in aws_secretsmanager_secret.this : secret.arn]
  # The secrets use the AWS managed key, which needs no extra KMS permission.
  external_secrets_kms_decrypt_all_keys = false

  associations = {
    this = {
      cluster_name    = module.eks.cluster_name
      namespace       = "external-secrets"
      service_account = "external-secrets"
    }
  }
}

# The API and the investigation worker read and write the same Kafka topics.
locals {
  msk_statements = [
    {
      sid = "MskCluster"
      actions = [
        "kafka-cluster:Connect",
        "kafka-cluster:DescribeCluster",
        # Both producers write without doubles (enable.idempotence), which is a right of its own.
        "kafka-cluster:WriteDataIdempotently",
      ]
      resources = [aws_msk_serverless_cluster.events.arn]
    },
    {
      sid = "MskTopics"
      actions = [
        "kafka-cluster:CreateTopic",
        "kafka-cluster:DescribeTopic",
        "kafka-cluster:ReadData",
        "kafka-cluster:WriteData",
      ]
      # arn:aws:kafka:<region>:<account>:topic/<cluster-name>/<cluster-uuid>/*
      resources = ["${replace(aws_msk_serverless_cluster.events.arn, ":cluster/", ":topic/")}/*"]
    },
    {
      sid       = "MskConsumerGroups"
      actions   = ["kafka-cluster:AlterGroup", "kafka-cluster:DescribeGroup"]
      resources = ["${replace(aws_msk_serverless_cluster.events.arn, ":cluster/", ":group/")}/*"]
    },
  ]
}

module "pod_identity_api" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.12"

  name                 = "${local.name}-api-java"
  attach_custom_policy = true

  policy_statements = local.msk_statements

  associations = {
    this = {
      cluster_name    = module.eks.cluster_name
      namespace       = var.app_namespace
      service_account = "commerce-api"
    }
  }
}

module "pod_identity_agent" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.12"

  name                 = "${local.name}-agent-service"
  attach_custom_policy = true

  policy_statements = concat(
    local.msk_statements,
    [
      {
        sid       = "ReadModelArtifacts"
        actions   = ["s3:GetObject", "s3:ListBucket"]
        resources = [aws_s3_bucket.mlflow.arn, "${aws_s3_bucket.mlflow.arn}/*"]
      },
    ],
    var.enable_bedrock_access ? [
      {
        sid       = "InvokeBedrockModels"
        actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
        resources = ["*"]
      },
    ] : [],
  )

  associations = {
    this = {
      cluster_name    = module.eks.cluster_name
      namespace       = var.app_namespace
      service_account = "commerce-agent"
    }
  }
}

module "pod_identity_mlflow" {
  source  = "terraform-aws-modules/eks-pod-identity/aws"
  version = "~> 2.12"

  name                 = "${local.name}-mlflow"
  attach_custom_policy = true

  policy_statements = [
    {
      sid       = "ListArtifactBucket"
      actions   = ["s3:ListBucket"]
      resources = [aws_s3_bucket.mlflow.arn]
    },
    {
      sid       = "ReadWriteArtifacts"
      actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
      resources = ["${aws_s3_bucket.mlflow.arn}/*"]
    },
  ]

  associations = {
    this = {
      cluster_name    = module.eks.cluster_name
      namespace       = var.app_namespace
      service_account = "commerce-mlflow"
    }
  }
}
