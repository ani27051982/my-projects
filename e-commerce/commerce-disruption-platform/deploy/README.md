<!-- Author: Animesh Kumar Dubey -->
# Deploying the Commerce Disruption Platform on Kubernetes

`helm/commerce-platform/` is a Helm chart for the three application services:

| Component | Image (default) | Port | Probes |
|---|---|---|---|
| `api-java` (Spring Boot, public API) | `commerce-api` | 8080 | `/actuator/health/liveness`, `/actuator/health/readiness` |
| `agent-service` (FastAPI, private) | `commerce-agent` | 8000 | `/health/live`, `/health/ready` |
| `frontend` (nginx, operator console) | `commerce-console` | 80 | `/` |

Each one can be switched off with `<component>.enabled=false` (`apiJava`, `agentService`, `frontend`).
Postgres, Redis, Qdrant, Kafka and Keycloak are **not** part of the chart; point `config.*` at your own.

## Prerequisites

- Kubernetes 1.27+ and Helm 3.
- Images built from `services/api-java`, `services/agents` and `frontend` and pushed to a registry the
  cluster can pull from. The console's API and OIDC URLs are baked in at build time
  (`VITE_API_URL`, `VITE_OIDC_URL`, `VITE_OIDC_REALM`, `VITE_OIDC_CLIENT_ID` build args).
- Reachable Postgres 16, Redis, Qdrant, Kafka (only when `apiJava.eventsEnabled=true`) and a Keycloak realm.
- A CNI that enforces NetworkPolicy (Calico, Cilium, ...) if you rely on the bundled policies.

## Install with your own values

1. Create the Secret (the chart never holds real secrets):

   ```bash
   kubectl create namespace commerce
   kubectl -n commerce create secret generic commerce-secrets \
     --from-literal=DATABASE_PASSWORD='...' \
     --from-literal=SERVICE_TOKEN="$(openssl rand -hex 32)" \
     --from-literal=OPENAI_API_KEY='...'
   ```

   The agent service builds its `DATABASE_URL` from `DATABASE_PASSWORD`, so a password with
   URL-reserved characters (`@ : / ? #` ...) must be stored URL-encoded.

2. Write a values file, for example `my-values.yaml`:

   ```yaml
   secrets:
     existingSecret: commerce-secrets
   config:
     database: {host: pg.internal, port: 5432, name: commerce, user: commerce}
     redisUrl: redis://redis.internal:6379/0
     kafkaBootstrapServers: kafka.internal:9092
     qdrantUrl: http://qdrant.internal:6333
     oidc:
       issuerUri: https://sso.example.com/realms/commerce
       jwkSetUri: http://keycloak.internal:8080/realms/commerce/protocol/openid-connect/certs
   apiJava:
     image: {repository: registry.example.com/commerce-api, tag: "0.1.0"}
     corsAllowedOrigins: https://commerce.example.com
     eventsEnabled: true
   agentService:
     image: {repository: registry.example.com/commerce-agent, tag: "0.1.0"}
   frontend:
     image: {repository: registry.example.com/commerce-console, tag: "0.1.0"}
   ingress:
     enabled: true
     className: nginx
     host: commerce.example.com
     tls: [{secretName: commerce-tls, hosts: [commerce.example.com]}]
   ```

3. Install:

   ```bash
   helm upgrade --install commerce-platform deploy/helm/commerce-platform -n commerce -f my-values.yaml
   ```

The optional Ingress routes `/` to the console and `/api` to `api-java`; actuator endpoints are not routed.

## CI in kind (`kind/`)

- `postgres.yaml` - a throwaway `postgres:16-alpine` Deployment + Service named `postgres`
  (db/user `commerce`, password from a Secret, no persistence).
- `values-kind.yaml` - uses the locally built images `commerce-api:ci`, `commerce-agent:ci` and
  `commerce-console:ci` with `pullPolicy: Never`; disables the agent service (CI has no model key);
  points `api-java` at the in-cluster Postgres; turns events off; sets an OIDC issuer the API never
  has to reach at startup; and creates the Secret from obviously fake values (`secrets.create=true`).
- `ci-install.sh` - applies Postgres, installs the chart, waits for the `api-java` and `frontend`
  rollouts (300s) and checks that `/actuator/health/readiness` returns `UP` from inside the cluster.
  On failure it prints pod status, events and logs.

```bash
kind create cluster --wait 120s
docker build -t commerce-api:ci services/api-java
docker build -t commerce-console:ci frontend
docker build -t commerce-agent:ci services/agents        # optional: not started in CI
kind load docker-image commerce-api:ci commerce-console:ci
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
| `terraform/azure/` | VNet + NAT, AKS (Cilium, workload identity, optional GPU pool), managed identities + federated credentials, PostgreSQL flexible server, Azure Managed Redis, Event Hubs (Kafka endpoint + both topics), Key Vault, ACR, Blob container for MLflow |
| `terraform/gcp/` | VPC + Cloud NAT, GKE Standard (Dataplane V2, Workload Identity, optional L4 pool), Cloud SQL for PostgreSQL, Memorystore for Valkey, Managed Service for Apache Kafka + both topics, Secret Manager, Artifact Registry, GCS for MLflow |
| `helm/commerce-platform/values-aws.yaml` | ALB Ingress (AWS Load Balancer Controller), Pod Identity service accounts, External Secrets from Secrets Manager, MSK IAM settings |
| `helm/commerce-platform/values-azure.yaml` | Application Gateway for Containers Ingress + cert-manager, workload identity annotations/labels, External Secrets from Key Vault, Event Hubs SASL settings |
| `helm/commerce-platform/values-gcp.yaml` | GKE Ingress on a static IP with a Google-managed certificate, Workload Identity annotations, External Secrets from Secret Manager, Managed Kafka OAUTHBEARER settings |
| `mlflow/Dockerfile` | MLflow server image with the PostgreSQL driver and the S3 / Azure Blob / GCS SDKs |

Each Terraform root has `versions.tf` (pinned major versions: AWS provider 6.x, AzureRM 5.x,
Google 8.x), `variables.tf` with defaults for a small development environment,
`terraform.tfvars.example`, `outputs.tf` (cluster name, kubeconfig command, registry, endpoints,
secret names, bucket) and a commented-out remote-state block in `backend.tf`. Generated
passwords go straight into the cloud secret store; the OpenAI key slot is filled by you later.

### Optional chart features (all off by default)

The defaults and `kind/values-kind.yaml` render exactly as before. The cloud values files turn
these on:

| Values | Renders |
|---|---|
| `externalSecrets.enabled` (+ `clusterSecretStore.create`) | `ExternalSecret` (and a `ClusterSecretStore`) that fills the Secret from a cloud secret store; needs External Secrets Operator |
| `<component>.serviceAccount.create`, `.annotations`, `.podLabels` | Service accounts for workload identity (`apiJava`, `agentService`, `mlflow`) |
| `config.redisUrlSecretKey` | `REDIS_URL` from the Secret instead of `config.redisUrl` |
| `agentService.ai.*`, `agentService.modelCache` | `LLM_PROVIDER`, `VLLM_BASE_URL`, `EMBEDDING_PROVIDER`, `EMBEDDING_DEVICE`, `TRIAGE_PROVIDER`, `TRIAGE_MODEL`, `MLFLOW_TRACKING_URI`, `RISK_MODEL_URI`, and a writable `HF_HOME` |
| `vllm.enabled` | vLLM (`vllm/vllm-openai:v0.35.0`) Deployment + Service on a GPU node (`nvidia.com/gpu` limit, toleration, node selector), private to the agent service |
| `mlflow.enabled` | MLflow tracking server + registry (PostgreSQL backend, proxied object-storage artifacts), private to the agent service |
| `<component>.autoscaling.enabled`, `<component>.pdb.enabled` | HorizontalPodAutoscaler and PodDisruptionBudget for `apiJava`, `agentService`, `frontend` |
| `<component>.service.annotations` | Service annotations, e.g. ALB health-check paths |
| `ingress.gke.managedCertificate`, `ingress.gke.httpsRedirect` | GKE `ManagedCertificate` and `FrontendConfig`, wired into the Ingress annotations |

`ExternalSecret`, `ClusterSecretStore`, `ManagedCertificate` and `FrontendConfig` are custom
resources, so offline kubeconform needs `-ignore-missing-schemas` for them (or a CRD schema
catalog such as datreeio/CRDs-catalog via `-schema-location`).

## Security notes

- Secrets come only from a Kubernetes Secret. `secrets.create=true` stores values in the Helm
  release and is meant for local clusters only.
- `api-java` and `agent-service` run as UID 10001, non-root, with a read-only root filesystem (an
  `emptyDir` is mounted at `/tmp`), no privilege escalation, all capabilities dropped and the
  `RuntimeDefault` seccomp profile. Service-account tokens are not mounted.
- The stock nginx image must start as root to bind port 80, so `frontend` drops all capabilities
  except `CHOWN`, `SETUID`, `SETGID` and `NET_BIND_SERVICE`, and keeps a writable root filesystem.
- With `networkPolicy.enabled` (default) all ingress to the release's pods is denied except:
  `api-java` on 8080 and `frontend` on 80 from anywhere, and `agent-service` on 8000 only from
  `api-java` pods. Egress is not restricted.
- The agent service holds the model key and calls the model provider; keep it private (no Service
  type LoadBalancer, no Ingress route).

## The agent service needs a model

With the default OpenAI providers, `agent-service` refuses to start without `OPENAI_API_KEY`. With `llmProvider: vllm` and `embeddingProvider: huggingface` it needs no OpenAI key; see the [cloud deployment guide](../docs/07-cloud-deployment.md). It also needs Postgres and Qdrant. With
`agentService.enabled=true` and `secrets.create=true`, the chart refuses to render unless
`secrets.values.OPENAI_API_KEY` is set. Without the agent service, `api-java` starts and serves
health checks, but endpoints that ask for agent analysis fail.
