<!-- Author: Animesh Kumar Dubey -->

# Deploying to AWS

Read the [shared stages](07-deploy-to-the-cloud.md) first; this page fills in the AWS commands.

## What Terraform creates

[deploy/terraform/aws](../deploy/terraform/aws): a VPC across three zones, an EKS cluster with a CPU node group and a GPU node group at zero nodes, RDS for PostgreSQL 16 with its master password in Secrets Manager, ElastiCache for Redis with TLS and an auth token, Amazon MSK with TLS, five ECR repositories, a Secrets Manager secret for the app, an S3 bucket for MLflow artifacts, and an IAM role that the chart's service account assumes through IRSA.

## Steps

1. **Sign in and create the infrastructure.**
   ```bash
   aws configure sso            # or any profile with admin rights in a sandbox account
   cd payments/corridor-router/deploy/terraform/aws
   cp terraform.tfvars.example terraform.tfvars
   terraform init && terraform plan -out tfplan && terraform apply tfplan
   ```
2. **Get cluster credentials.**
   ```bash
   aws eks update-kubeconfig --name $(terraform output -raw cluster_name) --region ap-south-1
   ```
3. **Push the images** to `$(terraform output -raw ecr_registry)` after
   `aws ecr get-login-password | docker login --username AWS --password-stdin <registry>`.
4. **Install the add-ons.**
   - AWS Load Balancer Controller (Helm chart `eks/aws-load-balancer-controller`) , with the Gateway API CRDs and its Gateway API support turned on, for the ALB.
   - External Secrets Operator, with a `ClusterSecretStore` for Secrets Manager that uses the IRSA role.
   - AWS Distro for OpenTelemetry collector, exporting traces to X-Ray.
   - For vLLM later: the NVIDIA device plugin, then `terraform apply -var gpu_node_count=1`.
5. **Store the secrets.** Put the keys from the shared guide into `$(terraform output -raw app_secret_name)`. `REDIS_CONNECTION_STRING` is `<redis_endpoint>:6379,ssl=true,password=<redis_auth_token>` and `REDIS_URL` is `rediss://:<redis_auth_token>@<redis_endpoint>:6379`. Create an `ExternalSecret` that writes the Kubernetes Secret `corridor-router-secrets`.
6. **Request a certificate** for `payouts.<your-domain>` in ACM, and optionally a WAF web ACL. Both go in a `LoadBalancerConfiguration` for the Gateway.
7. **Install the chart** with [values-aws.yaml](../deploy/helm/corridor-router/values-aws.yaml), filling in the registry, `app_role_arn`, `rds_endpoint`, `msk_bootstrap_brokers_tls`, the certificate ARN and your OIDC issuer.
8. **Point DNS at the ALB:** create a Route 53 alias record from `payouts.<your-domain>` to the ALB address in `kubectl -n corridor get gateway`.
9. **Check it** with the request in the shared guide.

## AWS notes

- MSK is set to TLS without client authentication inside the VPC, limited by a security group. For stronger control, switch MSK to IAM authentication and add the MSK IAM library to both clients.
- RDS supports IAM database authentication (turned on); the app uses a password today.
- Instead of self-hosting MLflow, Amazon SageMaker offers managed MLflow tracking servers that work with the same registry commands.

[Back to the project](../README.md)
