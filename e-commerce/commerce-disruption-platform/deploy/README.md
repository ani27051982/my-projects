<!-- Author: Animesh Kumar Dubey -->
# Deploying the Commerce Disruption Platform on Kubernetes

`helm/commerce-platform/` is a Helm chart for the whole platform:

| Component | Image | Port | What it is |
|---|---|---|---|
| `gateway` | `commerce-gateway` | 8088, health on 9080 | API gateway; the only one reachable from outside |
| `api-java` | `commerce-api` | 8080 | Cases, approvals, outbox, knowledge saga |
| `agent-service` | `commerce-agents` | 8000 | Triage, scoring, search index |
| `investigation-worker` | `commerce-agents` | none | The agents' investigations, from Kafka |
| `drift-monitor` | `commerce-agents` | none | Compares today's data with the models' |
| `frontend` | `commerce-console` | 8080 | nginx with the console |
| `ai-gateway` | Envoy AI Gateway | 1975, metrics on 1064 | Model keys, routes and token counts |
| `evaluation`, `learning`, `knowledge-upgrade` | `commerce-agents` | none | Optional jobs |
| `mlflow`, `vllm`, `reference-model` | | 5000, 8000, 8000 | Optional |

PostgreSQL, Redis, Qdrant, Kafka and Keycloak are **not** part of the chart; point `config.*` at your own.

## Prerequisites

- A current Kubernetes version and Helm 3.
- Images built from `services/gateway-java`, `services/api-java`, `services/agents` and `frontend`, in a
  registry the cluster can pull from.
- Reachable PostgreSQL 16 or later, Redis, Qdrant, Kafka and a Keycloak realm like
  [the local one](../infra/keycloak/commerce-realm.json).
- For a public address: a controller for the Kubernetes Gateway API, such as Envoy Gateway.
- A CNI that enforces NetworkPolicy (Calico, Cilium, a current kindnet, ...).

## Install with your own values

1. Create the Secret (the chart never holds real secrets):

   ```bash
   kubectl create namespace commerce
   kubectl -n commerce create secret generic commerce-secrets \
     --from-literal=DATABASE_PASSWORD='...' \
     --from-literal=SERVICE_CLIENT_SECRET='...' \
     --from-literal=OPENAI_API_KEY='...'
   ```

   `SERVICE_CLIENT_SECRET` is the secret of the `commerce-api` client in Keycloak. Store
   `DATABASE_PASSWORD` as it is; it may hold any character.

2. Write a values file, for example `my-values.yaml`:

   ```yaml
   secrets:
     existingSecret: commerce-secrets
   config:
     database: {host: pg.internal, port: 5432, name: commerce, user: commerce}
     redisUrl: redis://redis.internal:6379/0
     kafka: {bootstrapServers: "kafka.internal:9092"}
     qdrantUrl: http://qdrant.internal:6333
     oidc:
       issuerUri: https://sso.example.com/realms/commerce
   gateway: {image: {repository: registry.example.com/commerce-gateway}}
   apiJava: {image: {repository: registry.example.com/commerce-api}}
   agentService: {image: {repository: registry.example.com/commerce-agents}}
   frontend:
     image: {repository: registry.example.com/commerce-console}
     oidcUrl: https://sso.example.com
   publicRoute:
     enabled: true
     host: commerce.example.com
     gatewayClassName: eg
     tls: {enabled: true, secretName: commerce-tls}
   ```

3. Install:

   ```bash
   helm upgrade --install commerce-platform deploy/helm/commerce-platform -n commerce -f my-values.yaml
   ```

[`helm/check_chart.sh`](helm/check_chart.sh) lints the chart, renders it with every values file and with
every option on, and checks each object against its schema.
[`check_cloud.py`](../infra/scan/check_cloud.py) looks at the Terraform and the cloud guide, and warns 90 days
before a cloud ends the support of a Kubernetes version. CI runs both.

## CI in kind (`kind/`)

- `neighbours.yaml`: throwaway PostgreSQL, Redis, Qdrant, Redpanda and Keycloak, without storage.
- `values-kind.yaml`: the locally built images with the tag `ci`, the scripted stand-in model, and a
  Secret made of obviously fake values.
- `ci-install.sh`: installs both, waits for every pod, and runs `check_cluster.py`: sign in, open a
  case, investigate it and read the result, all through the gateway. When something fails it prints pod
  states, events and logs.

```bash
kind create cluster --wait 120s
docker build -t commerce-gateway:ci services/gateway-java
docker build -t commerce-api:ci services/api-java
docker build -t commerce-agents:ci services/agents
docker build -t commerce-console:ci frontend
kind load docker-image commerce-gateway:ci commerce-api:ci commerce-agents:ci commerce-console:ci
bash deploy/kind/ci-install.sh
kind delete cluster
```

## Cloud deployment (`terraform/` and `values-<cloud>.yaml`)

Nothing here has been applied to a cloud account. CI only checks formatting and validity
(`terraform fmt -check`, `terraform init -backend=false`, `terraform validate`, `helm template` +
kubeconform) without credentials. The step-by-step guide for each cloud is
[docs/07-cloud-deployment.md](../docs/07-cloud-deployment.md).

| Path | What it is |
|---|---|
| `terraform/aws/` | VPC, EKS (system node group + optional GPU group), EKS Pod Identity roles, RDS for PostgreSQL, ElastiCache Serverless for Valkey, MSK Serverless (IAM auth), Secrets Manager, ECR, S3 for MLflow |
| `terraform/azure/` | VNet + NAT, AKS (Cilium, workload identity, optional GPU pool), managed identities + federated credentials, PostgreSQL flexible server, Azure Managed Redis, Event Hubs (Kafka endpoint and all topics), Key Vault, ACR, Blob container for MLflow |
| `terraform/gcp/` | VPC + Cloud NAT, GKE Standard (Dataplane V2, Workload Identity, optional L4 pool), Cloud SQL for PostgreSQL, Memorystore for Valkey, Managed Service for Apache Kafka and all topics, Secret Manager, Artifact Registry, GCS for MLflow |
| `helm/commerce-platform/values-aws.yaml` | Gateway on an ALB (AWS Load Balancer Controller), Pod Identity service accounts, External Secrets from Secrets Manager, MSK IAM settings |
| `helm/commerce-platform/values-azure.yaml` | Gateway on Application Gateway for Containers + cert-manager, workload identity annotations/labels, External Secrets from Key Vault, Event Hubs SASL settings |
| `helm/commerce-platform/values-gcp.yaml` | GKE Gateway on a static IP, Workload Identity annotations, External Secrets from Secret Manager, Managed Kafka OAUTHBEARER settings |
| `mlflow/Dockerfile` | MLflow server image with the PostgreSQL driver and the S3 / Azure Blob / GCS SDKs |

Each Terraform root has `versions.tf` (pinned major versions: AWS provider 6.x, AzureRM 5.x,
Google 8.x), `variables.tf` with defaults for a small development environment,
`terraform.tfvars.example`, `outputs.tf` (cluster name, kubeconfig command, registry, endpoints,
secret names, bucket) and a commented-out remote-state block in `backend.tf`. Generated
passwords go straight into the cloud secret store; the OpenAI key slot is filled by you later.

### Optional chart features (all off by default)

| Values | Renders |
|---|---|
| `publicRoute.enabled` | A `Gateway` and an `HTTPRoute` to the API gateway |
| `externalSecrets.enabled` (+ `clusterSecretStore.create`) | An `ExternalSecret` (and a `ClusterSecretStore`) that fills the Secret from a cloud secret store |
| `aiGateway.mode: controller` | Routes and backends for the Envoy AI Gateway controller in place of the standalone pod |
| `monitoring.enabled` | The alert rules for the Prometheus Operator |
| `jobs.evaluation`, `jobs.learning`, `jobs.knowledgeUpgrade` | The nightly evaluation with the real model, weekly learning from closed cases, and the one-time upgrade of old search points |
| `vllm.enabled`, `vllm.lora.enabled` | vLLM on a GPU node, with a fine-tuned adapter from MLflow beside the base model |
| `mlflow.enabled` | MLflow server and registry (PostgreSQL, artifacts in object storage) |
| `<component>.autoscaling.enabled`, `<component>.pdb.enabled` | Autoscaling and disruption budgets |
| `<component>.serviceAccount.*`, `.podLabels` | Service accounts for the clouds' workload identity |

## Security notes

- Secrets come only from a Kubernetes Secret. `secrets.create=true` stores values in the Helm release and
  is meant for local clusters only.
- Every pod of ours runs as a normal user with a read-only root file system, no added rights and the
  `RuntimeDefault` seccomp profile.
- With `networkPolicy.enabled` (default) every connection to the release's pods is refused except the
  listed ones. The gateway takes traffic only from `networkPolicy.ingressFrom`, which has to name the load balancer; the
  cloud values files name its addresses. The API takes it only from the
  gateway; the agent service only from the API.
- Only the AI gateway has the model key.
