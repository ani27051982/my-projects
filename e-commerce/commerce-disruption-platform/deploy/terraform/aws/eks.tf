# Author: Animesh Kumar Dubey
# EKS with a system/app managed node group and an optional, tainted GPU node group for vLLM.

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 21.30"

  name               = local.name
  kubernetes_version = var.kubernetes_version

  # Public API endpoint so you can run kubectl from your machine; restrict the CIDRs.
  # Production: private endpoint only, reached through a VPN or bastion.
  endpoint_public_access       = true
  endpoint_public_access_cidrs = var.cluster_endpoint_public_access_cidrs

  # The identity that runs terraform apply becomes cluster admin through an access entry.
  enable_cluster_creator_admin_permissions = true

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  addons = {
    coredns = {}
    # Pod Identity: pods get AWS credentials for their service account, no OIDC trust setup needed.
    eks-pod-identity-agent = {
      before_compute = true
    }
    kube-proxy = {}
    # Resource metrics for the HorizontalPodAutoscalers (EKS community add-on).
    metrics-server = {}
    vpc-cni = {
      before_compute = true
      # Off by default. Without it the cluster accepts the chart's network policies and ignores them.
      configuration_values = jsonencode({ enableNetworkPolicy = "true" })
    }
  }

  eks_managed_node_groups = {
    system = {
      ami_type       = "AL2023_x86_64_STANDARD"
      instance_types = var.system_node_instance_types
      min_size       = var.system_node_min_count
      max_size       = var.system_node_max_count
      desired_size   = var.system_node_desired_count

      labels = {
        "commerce.io/pool" = "system"
      }
    }

    # Created only when enable_gpu_pool = true. The NVIDIA AL2023 AMI ships the driver and the
    # container toolkit; install the NVIDIA device plugin so pods can request nvidia.com/gpu.
    gpu = {
      create         = var.enable_gpu_pool
      ami_type       = "AL2023_x86_64_NVIDIA"
      instance_types = var.gpu_instance_types
      min_size       = 0
      max_size       = var.gpu_node_max_count
      desired_size   = var.gpu_node_desired_count

      # Room for the vLLM image and downloaded model weights.
      block_device_mappings = {
        xvda = {
          device_name = "/dev/xvda"
          ebs = {
            volume_size           = 200
            volume_type           = "gp3"
            encrypted             = true
            delete_on_termination = true
          }
        }
      }

      labels = {
        "commerce.io/pool"       = "gpu"
        "nvidia.com/gpu.present" = "true"
      }

      # Only pods that tolerate this taint (vLLM) are scheduled on GPU nodes.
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
