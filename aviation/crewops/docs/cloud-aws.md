<!-- Author: Animesh Kumar Dubey -->

# CrewOps on AWS

AWS is the recommended cloud for CrewOps: the flight and weather data are US public data, Amazon MSK and
EKS GPU node groups cover Kafka and the LLM without extra products, and MongoDB Atlas runs on AWS with a
private link into the VPC. Terraform is in [`deploy/terraform/aws`](../deploy/terraform/aws) and the Helm
overrides in [`deploy/helm/crewops/values-aws.yaml`](../deploy/helm/crewops/values-aws.yaml).

**Nothing has been deployed.** CI only runs `terraform fmt -check`, `terraform init -backend=false` and
`terraform validate`, renders the chart with `helm template`, and compares the chart's values with Terraform
([`deploy/check_cloud.py`](../deploy/check_cloud.py): secret names, the Kafka and Redis sign-in, the certificate
and health path of the load balancer, the Kubernetes version, Azure's subnets and event hubs). The steps below are what an apply would take.

## Services per component

| Component | AWS service | Notes |
|---|---|---|
| Kubernetes | Amazon EKS, managed node groups `cpu`, `batch` (Spot, starts at 0) and `gpu` (starts at 0) | VPC CNI with NetworkPolicy enforcement switched on |
| GPU for vLLM | `g6.xlarge` (NVIDIA L4), AL2023 NVIDIA AMI, tainted `nvidia.com/gpu` | `gpu_node_count = 0` by default: no cost until you scale it |
| PostgreSQL 17 | Amazon RDS for PostgreSQL, gp3, Multi-AZ when `high_availability = true` | Terraform makes the password (`terraform output -raw postgres_password`); it stays the same until you change it. One managed by RDS would change every seven days, and the pods read theirs only at the start |
| Cache | Amazon ElastiCache (Valkey 8), TLS and auth token | Holds only rebuildable data (risk board, duty totals, NOTAM cache, idempotency keys, locks) |
| Kafka | Amazon MSK with IAM auth on port 9098 (`kafka_mode = "msk"`) | The pods sign in with their IAM role; the chart's setup Job makes the topics, because MSK makes none by itself. Or `kafka_mode = "self-hosted"`: the Redpanda Helm chart in the cluster |
| MongoDB 8 | MongoDB Atlas on AWS (M10 for dev, M30 three-node for prod) with PrivateLink | Amazon DocumentDB implements only part of the MongoDB API, so it is not used |
| Object storage | Amazon S3: `lake` (raw, curated, snapshots) and `mlflow` buckets, versioned, KMS | Raw files move to Standard-IA after 30 days |
| Images | Amazon ECR, immutable tags, scan on push | One repository per image under `crewops/` |
| Secrets | AWS Secrets Manager, read by External Secrets Operator | Entries are created empty; values are set outside Terraform |
| Pod identity | EKS Pod Identity association for the `crewops` service account | One role: read the runtime secrets, the two buckets, MSK through IAM |
| Way in and TLS | Gateway API through the AWS Load Balancer Controller (GatewayClass `aws-alb`, controller `gateway.k8s.aws/alb`, an ALB with target type ip and the health paths from the chart's `TargetGroupConfiguration` objects), ACM certificate, AWS WAF | Only the api-gateway and the console are routed; Ingress is a fallback (`ingress.enabled`) |
| Metrics and traces | Amazon Managed Service for Prometheus, Amazon Managed Grafana, ADOT collector to X-Ray | The chart's ServiceMonitors and PrometheusRule work with the Prometheus Operator or ADOT |
| Logs | Amazon CloudWatch Logs (Container Insights / Fluent Bit for stdout; ADOT for OTLP logs), Logs Insights for queries | Or the chart's own collector, Loki and Alertmanager (`observability.*`) |
| Alerts | Amazon Managed Service for Prometheus alert manager (the same rules as `files/prometheus-alerts.yml`), CloudWatch alarms on log metric filters, SNS to mail or chat | The Loki log rules become CloudWatch metric filters (`gate failed`, error bursts) |
| Autoscaling | HPA on CPU (Terraform installs the `metrics-server` add-on), KEDA on Kafka lag for risk-engine and recovery-solver | KEDA reads MSK with an IAM identity of its own (`TriggerAuthentication` named `keda-msk-iam`, step 5) |
| Airflow | Amazon MWAA, or the official Airflow chart on EKS with the KubernetesExecutor | The orchestrator's pods carry `app.kubernetes.io/name: orchestrator` to reach ingest-service |
| Sign-in | Keycloak on EKS (realm `crewops`), or Amazon Cognito | The chart only needs the issuer address |

## Steps

1. **State.** Create an S3 bucket for Terraform state, then uncomment the `backend "s3"` block in
   `versions.tf` and fill it in. The state holds the passwords of PostgreSQL and the cache, so keep the bucket private
   and encrypted.
2. **Apply the platform.** From `deploy/terraform/aws`:
   `terraform init && terraform plan -out plan && terraform apply plan`. Defaults give a dev environment in
   `us-east-1` with no GPU nodes; set `high_availability = true` and `environment = "prod"` for production.
3. **MongoDB Atlas.** Create a project and an M10 (dev) or M30 (prod) cluster on AWS in the same region, add a
   PrivateLink endpoint into the VPC, and create a database user for `crewops`.
4. **Secrets.** Put a value into each of the six entries listed by `terraform output runtime_secret_names`; while one is
   empty, External Secrets makes no Secret at all. `db-password` is `postgres_password`, `postgres-dsn`
   `postgresql://crewops:<password>@<postgres_endpoint>:5432/crewops`, `mongo-url` comes from Atlas, `redis-url` is
   `rediss://:<cache_auth_token>@<cache_endpoint>:6379/0` (Java and Python both use it), `roster-client-secret` the
   secret of the Keycloak client `crew-ops-api`, and `service-token` any long random string. Percent-encode special
   characters in passwords. The names hold the environment (`crewops/dev/...`): with `environment = "prod"` change
   `externalSecrets.keys` in `values-aws.yaml` too.
5. **Cluster add-ons.** Install the Gateway API CRDs (standard channel, 1.5 or later) and the AWS Load Balancer
   Controller with its Gateway API feature switched on (the values also need a release that has the kinds
   `LoadBalancerConfiguration` and `TargetGroupConfiguration`), External Secrets Operator (with a
   `ClusterSecretStore` named `aws-secrets-manager`), KEDA, the NVIDIA device plugin (only when using the GPU
   group) and the Prometheus Operator or ADOT. For KEDA, give the operator an IAM role that may describe the topics and
   groups of the cluster and create the namespace `crewops` with a `TriggerAuthentication` `keda-msk-iam` in it that has
   `podIdentity: {provider: aws}`; the chart sets the rest (`sasl`, `saslTokenProvider`, `awsRegion`).
   MLflow itself is not part of the chart: run the `crewops-mlflow` image where `config.mlflowTrackingUri` points, with
   `MLFLOW_SERVER_ALLOWED_HOSTS` set to that name and port (here `mlflow.mlops:5000`), or MLflow answers 403.
6. **Images.** Build and push the seven images to the registry from `terraform output ecr_registry`
   (the same builds as CI's `docker` job, tagged with the release version), but with the AWS parts switched on:
   `--build-arg EXTRAS=mlops,otel,cloud` for `crewops-python` (S3 and the MSK sign-in) and
   `--build-arg MAVEN_PROFILES=aws` for `crew-ops-api`, `roster-service` and `notification-service`. Without them the
   pods can reach neither the lake nor Kafka.
7. **The load balancer.** The default scheme is internal, and an ALB closes a connection after 60 seconds without
   data. The event stream (`/api/v1/stream`) sends nothing while nothing happens, so give the ALB more time:

   ```bash
   kubectl apply -f - <<'EOF'
   apiVersion: gateway.networking.k8s.io/v1
   kind: GatewayClass
   metadata: {name: aws-alb}
   spec: {controllerName: gateway.k8s.aws/alb}
   ---
   apiVersion: gateway.k8s.aws/v1beta1
   kind: LoadBalancerConfiguration
   metadata: {name: crewops-alb, namespace: crewops}
   spec:
     scheme: internet-facing
     loadBalancerAttributes:
       - {key: idle_timeout.timeout_seconds, value: "1800"}
   EOF
   ```

   Request a certificate for your host in ACM and confirm it there; the controller finds it by the host name of the Gateway. To name it
   yourself, add `listenerConfigurations: [{protocolPort: "HTTPS:443", defaultCertificate: <ARN>}]`; for a WAF add
   `wafV2: {webACL: <ARN>}`.
8. **Install.** Fill the placeholders in `values-aws.yaml` from `terraform output`, then
   `helm upgrade --install crewops deploy/helm/crewops -n crewops --create-namespace -f deploy/helm/crewops/values-aws.yaml`
   and `helm test crewops -n crewops`.
9. **Load the roster.** The chart's setup Job makes the network tables and the Kafka topics; `kubectl -n crewops get job crewops-setup`
   must show it complete. Once roster-service is ready (it makes its own tables at its first start), load the
   simulated airline's roster, or no plan can be approved:
   `kubectl -n crewops exec deploy/crewops-ingest-service -- crewops roster seed`.
10. **GPU (optional, costs money).** `terraform apply -var gpu_node_count=1`, then
   `helm upgrade ... --set vllm.enabled=true` (Qwen2.5-7B-Instruct). Only vLLM uses the GPU.

## What has been tried, and what has not

- Tried without a cloud: `terraform validate` with the aws provider 5.100, the lake through the S3 API (a
  local stand-in server), the token sign-in of the Python services against Apache Kafka 3.9 with test tokens, and Redis
  with TLS and a password from Java.
- Not tried: a real MSK cluster, IAM policies, EKS Pod Identity for the pods and KEDA, RDS, the ALB and
  its health checks. Expect to correct something on the first install.
- An approved change of the duty rules reaches roster-service only. risk-engine and recovery-solver keep
  `rules/part117.json` from their image, so build a new image for a new rule set.

## Logs, alerts, scanning and the way in

- **Way in.** The chart creates a Gateway (class `aws-alb`) and HTTPRoutes. The platform creates the GatewayClass
  and a `LoadBalancerConfiguration` named `crewops-alb` (step 7). The listener has no `tls` block, because the
  controller does not read Kubernetes Secrets. Check the field names against your controller version: its Gateway API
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

`high_availability = true` changes the zones, brokers and copies, not the sizes. For the prod column also set
`cpu_node_count = 6`, `db_instance_class = "db.r7g.large"` and `cache_node_type = "cache.t4g.medium"`.

| Item | Dev (defaults) | Prod (as above) |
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
