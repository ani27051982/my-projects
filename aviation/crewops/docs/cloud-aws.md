<!-- Author: Animesh Kumar Dubey -->

# CrewOps on AWS

AWS is the recommended cloud for CrewOps: the flight and weather data are US public data, Amazon MSK and
EKS GPU node groups cover Kafka and the LLM without extra products, and MongoDB Atlas runs on AWS with a
private link into the VPC. Terraform is in [`deploy/terraform/aws`](../deploy/terraform/aws) and the Helm
overrides in [`deploy/helm/crewops/values-aws.yaml`](../deploy/helm/crewops/values-aws.yaml).

**Nothing has been deployed.** CI only runs `terraform fmt -check`, `terraform init -backend=false` and
`terraform validate`, and renders the chart with `helm template`. The steps below are what an apply would take.

## Services per component

| Component | AWS service | Notes |
|---|---|---|
| Kubernetes | Amazon EKS, managed node groups `cpu`, `batch` (Spot, starts at 0) and `gpu` (starts at 0) | VPC CNI with NetworkPolicy enforcement switched on |
| GPU for vLLM or the GPU forecaster | `g6.xlarge` (NVIDIA L4), AL2023 NVIDIA AMI, tainted `nvidia.com/gpu` | `gpu_node_count = 0` by default: no cost until you scale it |
| PostgreSQL 17 | Amazon RDS for PostgreSQL, gp3, Multi-AZ when `high_availability = true` | Master password managed by RDS in Secrets Manager |
| Cache | Amazon ElastiCache (Valkey 8), TLS and auth token | Holds only rebuildable data (risk board, duty totals, NOTAM cache, idempotency keys, locks) |
| Kafka | Amazon MSK with IAM auth (`kafka_mode = "msk"`) | Or `kafka_mode = "self-hosted"`: the Redpanda Helm chart in the cluster |
| MongoDB 8 | MongoDB Atlas on AWS (M10 for dev, M30 three-node for prod) with PrivateLink | Amazon DocumentDB implements only part of the MongoDB API, so it is not used |
| Object storage | Amazon S3: `lake` (raw, curated, snapshots) and `mlflow` buckets, versioned, KMS | Raw files move to Standard-IA after 30 days |
| Images | Amazon ECR, immutable tags, scan on push | One repository per image under `crewops/` |
| Secrets | AWS Secrets Manager, read by External Secrets Operator | Entries are created empty; values are set outside Terraform |
| Pod identity | EKS Pod Identity association for the `crewops` service account | One role: read the runtime secrets, the two buckets, MSK through IAM |
| Way in and TLS | Gateway API through the AWS Load Balancer Controller (GatewayClass `aws-alb`, controller `gateway.k8s.aws/alb`, an ALB with target type ip), ACM certificate, AWS WAF | Only the api-gateway and the console are routed; Ingress is a fallback (`ingress.enabled`) |
| Metrics and traces | Amazon Managed Service for Prometheus, Amazon Managed Grafana, ADOT collector to X-Ray | The chart's ServiceMonitors and PrometheusRule work with the Prometheus Operator or ADOT |
| Logs | Amazon CloudWatch Logs (Container Insights / Fluent Bit for stdout; ADOT for OTLP logs), Logs Insights for queries | Or the chart's own collector, Loki and Alertmanager (`observability.*`) |
| Alerts | Amazon Managed Service for Prometheus alert manager (the same rules as `files/prometheus-alerts.yml`), CloudWatch alarms on log metric filters, SNS to mail or chat | The Loki log rules become CloudWatch metric filters (`gate failed`, error bursts) |
| Autoscaling | HPA on CPU, KEDA on Kafka lag for risk-engine and recovery-solver | KEDA reads MSK with IAM (`TriggerAuthentication` named `keda-msk-iam`) |
| Airflow | Amazon MWAA, or the official Airflow chart on EKS with the KubernetesExecutor | The orchestrator's pods carry `app.kubernetes.io/name: orchestrator` to reach ingest-service |
| Sign-in | Keycloak on EKS (realm `crewops`), or Amazon Cognito | The chart only needs the issuer address |

## Steps

1. **State.** Create an S3 bucket for Terraform state, then uncomment the `backend "s3"` block in
   `versions.tf` and fill it in.
2. **Apply the platform.** From `deploy/terraform/aws`:
   `terraform init && terraform plan -out plan && terraform apply plan`. Defaults give a dev environment in
   `us-east-1` with no GPU nodes; set `high_availability = true` and `environment = "prod"` for production.
3. **MongoDB Atlas.** Create a project and an M10 (dev) or M30 (prod) cluster on AWS in the same region, add a
   PrivateLink endpoint into the VPC, and create a database user for `crewops`.
4. **Secrets.** Put values into the five entries listed by `terraform output runtime_secret_names`:
   `postgres-dsn`, `mongo-url` (from Atlas), `redis-url` (`rediss://:<token>@<cache endpoint>:6379/0`),
   `service-token` (a long random string) and `db-password`.
5. **Cluster add-ons.** Install the Gateway API CRDs (standard channel, 1.5 or later) and the AWS Load Balancer
   Controller with its Gateway API feature switched on, External Secrets Operator (with a
   `ClusterSecretStore` named `aws-secrets-manager`), KEDA, the NVIDIA device plugin (only when using the GPU
   group) and the Prometheus Operator or ADOT.
6. **Images.** Build and push the seven images to the registry from `terraform output ecr_registry`
   (the same builds as CI's `docker` job, tagged with the release version).
7. **Install.** Fill the placeholders in `values-aws.yaml` from `terraform output`, then
   `helm upgrade --install crewops deploy/helm/crewops -n crewops --create-namespace -f deploy/helm/crewops/values-aws.yaml`
   and `helm test crewops -n crewops`.
8. **GPU (optional, costs money).** `terraform apply -var gpu_node_count=1`, then
   `helm upgrade ... --set vllm.enabled=true` (Qwen2.5-7B-Instruct) or `--set services.delay-forecaster.gpu.enabled=true`.

## Logs, alerts, scanning and the way in

- **Way in.** The chart creates a Gateway (class `aws-alb`) and HTTPRoutes. The platform creates the GatewayClass
  and a `LoadBalancerConfiguration` named `crewops-alb` (internet-facing; the ACM certificate the controller finds
  for the host; the WAF web ACL). Check the field names against your controller version: its Gateway API
  support is new. Alternative: Envoy Gateway behind a Network Load Balancer (`gatewayClassName: eg`).
- **Logs.** Container Insights (or Fluent Bit) sends every pod's JSON stdout to CloudWatch Logs; the ADOT
  collector at `config.otlpEndpoint` takes the services' OTLP logs and traces. Search with Logs Insights, for
  example `fields @timestamp, level, message | filter service = "crew-ops-api" and level = "ERROR"`.
- **Alerts.** Load `deploy/helm/crewops/files/prometheus-alerts.yml` into Amazon Managed Service for Prometheus
  as a rule group, point its alert manager at SNS, and add CloudWatch metric filters for the two log alerts.
- **Security scanning.** CI scans every image and the source dependencies with Syft and Grype before anything
  is pushed (see the runbook). In the cloud, keep the registry's own scanning on as a second look: ECR enhanced scanning (Amazon Inspector) on push.
- **Workload identity between services.** With Keycloak 26.6 or later, `workloadIdentity.enabled=true` lets
  crew-ops-api sign in to Keycloak (to call roster-service) with its Kubernetes service account token instead of a
  client secret. Keycloak must reach the EKS cluster's OIDC issuer (public by default).

## Rough monthly cost (estimate)

On-demand list prices in `us-east-1` as last seen, 730 hours a month, before taxes and data transfer beyond a
few GB. **An estimate only**: check the AWS Pricing Calculator before you rely on it.

| Item | Dev (defaults) | Prod (`high_availability = true`) |
|---|---:|---:|
| EKS control plane | $73 | $73 |
| CPU nodes (3 × m7i.xlarge dev, 6 prod) | $440 | $880 |
| NAT gateways (1 dev, 3 prod) | $45 | $120 |
| RDS PostgreSQL (db.t4g.medium dev; db.r7g.large Multi-AZ prod) | $55 | $380 |
| ElastiCache Valkey (1 × t4g.small dev; 2 × t4g.medium prod) | $25 | $100 |
| Amazon MSK (2 × kafka.m7g.large dev; 3 prod), 100 GB each | $320 | $480 |
| MongoDB Atlas (M10 dev; M30 prod) | $60 | $400 |
| ALB, WAF | $30 | $50 |
| S3, ECR, Secrets Manager | $10 | $30 |
| Managed Prometheus and Grafana, logs | $40 | $120 |
| **Total without GPU** | **about $1,100** | **about $2,630** |
| One g6.xlarge GPU node, if switched on | +$590 | +$590 |

The biggest levers are MSK (self-hosted Redpanda on the CPU nodes saves most of it in dev), the node count,
and keeping the GPU group at zero.
