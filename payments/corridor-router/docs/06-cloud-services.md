<!-- Author: Animesh Kumar Dubey -->

# Recommended cloud services

Corridor Router runs the same way on every cloud: the containers go to a managed Kubernetes cluster through the [Helm chart](../deploy/helm/corridor-router), and the stateful parts use each cloud's managed service. The [Terraform](../deploy/terraform) creates every service in the table that is marked "Terraform".

| Component | What it does here | AWS | Azure | Google Cloud |
|---|---|---|---|---|
| Kubernetes (Terraform) | Runs the gateway, payout API, route policy, workers and feature server | Amazon EKS with managed node groups | Azure Kubernetes Service (AKS) | Google Kubernetes Engine (GKE) Standard, Dataplane V2 |
| Network policy | Enforces the chart's NetworkPolicy objects | VPC CNI network policy | Azure CNI with Calico | Dataplane V2 (built in) |
| Container registry (Terraform) | Holds the five images | Amazon ECR | Azure Container Registry | Artifact Registry |
| PostgreSQL (Terraform) | Payouts, decisions with propensities, attempts, webhooks, review queue | Amazon RDS for PostgreSQL 16 | Azure Database for PostgreSQL Flexible Server | Cloud SQL for PostgreSQL 16 |
| Redis (Terraform) | Rate limits, shared switches and the Feast online store for route health | Amazon ElastiCache for Redis | Azure Managed Redis | Memorystore for Redis |
| Kafka (Terraform) | Attempt outcome and payout events | Amazon MSK | Azure Event Hubs (Kafka endpoint) | Managed Service for Apache Kafka |
| ClickHouse | Analytics, weekly report and training data (optional) | ClickHouse Cloud on AWS, or the ClickHouse operator on EKS | ClickHouse Cloud on Azure, or the operator on AKS | ClickHouse Cloud on Google Cloud, or the operator on GKE |
| Partner signing keys | Signs payment messages | AWS CloudHSM (PKCS#11), or a PKCS#12 file in Secrets Manager | Azure Cloud HSM (PKCS#11), or a file in Key Vault | Cloud HSM through its PKCS#11 library, or a file in Secret Manager |
| Secrets (Terraform) | Merchant API keys, service client secret, webhook secret, passwords | AWS Secrets Manager with External Secrets Operator | Azure Key Vault with External Secrets Operator | Secret Manager with External Secrets Operator |
| Workload identity (Terraform) | Lets pods read secrets and models without keys | IAM roles for service accounts (IRSA) | Microsoft Entra Workload ID | GKE Workload Identity |
| Model artifacts (Terraform) | MLflow artifact store: policy.npz, policy.onnx, fx_forecaster.joblib | Amazon S3 | Azure Blob Storage | Cloud Storage |
| MLflow tracking server | Experiments and the model registry with champion and candidate aliases | MLflow on EKS with an RDS database, or Amazon SageMaker managed MLflow | MLflow on AKS with a PostgreSQL database, or Azure Machine Learning (MLflow compatible) | MLflow on GKE with a Cloud SQL database |
| Training and tuning | Nightly retraining (chart CronJob) and Ray Tune searches | CronJob on EKS; KubeRay for Ray Tune | CronJob on AKS; KubeRay for Ray Tune | CronJob on GKE; KubeRay for Ray Tune |
| GPU (Terraform, scaled to zero) | vLLM server for the reason normaliser | g5.xlarge node group (NVIDIA A10G) | Standard_NC4as_T4_v3 pool (NVIDIA T4) | g2-standard-8 pool (NVIDIA L4) |
| Operator sign-in | OIDC tokens for the operator API | Keycloak on EKS, or Amazon Cognito | Keycloak on AKS, or Microsoft Entra ID | Keycloak on GKE, or Identity Platform |
| Public entry and TLS | Public HTTPS for the gateway, through the Kubernetes Gateway API | AWS Load Balancer Controller with its Gateway API support (class `aws-alb`), ACM certificate, AWS WAF | Application Gateway for Containers (class `azure-alb-external`) | GKE Gateway (class `gke-l7-global-external-managed`), Certificate Manager, Cloud Armor |
| DNS | Name for the API | Route 53 | Azure DNS | Cloud DNS |
| Tracing | OpenTelemetry traces from both services | AWS Distro for OpenTelemetry to AWS X-Ray | OpenTelemetry Collector to Azure Monitor Application Insights | OpenTelemetry Collector to Cloud Trace |
| Metrics and dashboards | Prometheus metrics and the Grafana dashboard in infra/observability | Amazon Managed Service for Prometheus and Amazon Managed Grafana | Azure Monitor managed Prometheus and Azure Managed Grafana | Google Cloud Managed Service for Prometheus and Grafana |
| Logs | OpenTelemetry logs with masked accounts; Loki in the local stack | CloudWatch Logs through the collector | Azure Monitor Log Analytics through the collector | Cloud Logging through the collector |
| Alerts | The rules in the chart, sent by mail | Amazon Managed Service for Prometheus alert manager | Azure Monitor managed Prometheus rule groups | Managed Service for Prometheus rules |

## Why these choices

- **Managed data services** take backups, patching and failover off the team; the chart only needs their endpoints and secrets.
- **Redis for Feast** keeps route health reads under a millisecond, which matters because every routing decision reads it.
- **Kafka-compatible services** let the same Java producer and Python consumer run everywhere; only the security settings change (SSL on MSK, SASL_SSL on Event Hubs and Google Managed Kafka).
- **Workload identity** means no cloud keys live in the cluster.
- **GPU pools start at zero nodes.** The rules or the Hugging Face model on CPU normalise reasons until you choose to pay for vLLM.

## Rough monthly cost drivers

Prices change, so check each cloud's calculator. The main drivers, from largest to smallest, are:

1. The GPU node, if you scale it up (one A10G, T4 or L4 node running all month is the biggest single item).
2. Kubernetes worker nodes with 4 vCPUs each: three on AWS and Google Cloud, two at the start on Azure.
3. Managed Kafka (MSK brokers, Event Hubs throughput units or Managed Kafka vCPUs).
4. PostgreSQL (doubles with high availability).
5. Redis, NAT gateways, load balancers and logs.

A dev environment with `high_availability = false` and `gpu_node_count = 0` keeps every item at its smallest size.

[Back to the project](../README.md)
