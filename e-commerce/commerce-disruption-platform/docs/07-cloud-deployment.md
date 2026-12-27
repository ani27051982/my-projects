<!-- Author: Animesh Kumar Dubey -->

# Cloud Deployment Guide: AWS, Azure and Google Cloud

> **Nothing in this guide has been applied.** No cloud account was used to write it, no resource
> exists, and nothing has cost money. CI only runs `terraform fmt -check`, `terraform init
> -backend=false` and `terraform validate` for each cloud, plus `helm template` and kubeconform,
> all without credentials. Every command below is for you to run yourself, in your own account,
> when you decide to. Commands that create billable resources are marked **(costs money)**.

This guide deploys the platform to one managed Kubernetes cloud: Amazon EKS, Azure Kubernetes
Service or Google Kubernetes Engine. Pick one section and follow it from top to bottom. The
infrastructure code is in [`deploy/terraform/`](../deploy/terraform/) and the Helm values in
[`deploy/helm/commerce-platform/`](../deploy/helm/commerce-platform/).

## Contents

- [What gets deployed](#what-gets-deployed)
- [Before you start (all clouds)](#before-you-start-all-clouds)
- [AWS (EKS)](#aws-eks)
- [Azure (AKS)](#azure-aks)
- [Google Cloud (GKE)](#google-cloud-gke)
- [Shared steps](#shared-steps): images, database password, Keycloak, Qdrant, vLLM, MLflow,
  verification, tear down
- [Kafka authentication by cloud](#kafka-authentication-by-cloud)
- [Keycloak or a managed identity provider](#keycloak-or-a-managed-identity-provider)
- [Observability](#observability)
- [Rough monthly cost drivers](#rough-monthly-cost-drivers)
- [Recommended managed services](#recommended-managed-services)
- [Which cloud to pick](#which-cloud-to-pick)

## What gets deployed

| Layer | Created by Terraform | Installed in the cluster by you |
|---|---|---|
| Network | VPC/VNet, private subnets, NAT, private DNS | |
| Kubernetes | EKS / AKS / GKE Standard, system/app node pool, optional GPU pool (0 nodes unless `enable_gpu_pool = true`, tainted `nvidia.com/gpu`) | Gateway API controller (AWS and Azure; GKE has its own), External Secrets Operator, Envoy AI Gateway, NVIDIA device plugin (AWS, Azure), cert-manager (Azure) |
| Workload identity | IAM roles + EKS Pod Identity / managed identities + federated credentials / Google service accounts + Workload Identity bindings | Annotated service accounts (rendered by the chart) |
| PostgreSQL 17 | RDS / Flexible Server / Cloud SQL, private only | Databases `mlflow` and `keycloak` on AWS (Terraform creates them on Azure and GCP) |
| Redis-compatible cache | ElastiCache Serverless for Valkey / Azure Managed Redis / Memorystore for Valkey | |
| Kafka | MSK Serverless (IAM auth) / Event Hubs Kafka endpoint / Managed Service for Apache Kafka | Topics on AWS: the API creates them when it starts (Terraform creates them on Azure and GCP) |
| Secrets | Secrets Manager / Key Vault / Secret Manager with generated DB password, the API's client secret for Keycloak, Keycloak admin password and an empty OpenAI key slot | `ExternalSecret` + `ClusterSecretStore` (rendered by the chart) |
| Registry | ECR repositories / ACR / Artifact Registry | Your images |
| Object storage | S3 / Blob container / GCS bucket for MLflow artifacts | |
| Applications | | gateway, API, agents, investigation worker, drift monitor, console, MLflow, optional vLLM (this chart); Keycloak (operator); Qdrant (its chart) |

How the pieces fit:

- Secrets never pass through Git or Helm values. Terraform generates passwords straight into the
  cloud secret store; External Secrets Operator copies them into the Kubernetes Secret
  `commerce-secrets`, which the pods read.
- Pods get cloud permissions only through their Kubernetes service account (workload identity):
  `commerce-api` (Kafka), `commerce-agent` (Kafka, model artifacts, optional managed LLM),
  `commerce-mlflow` (artifact bucket), `external-secrets` (secret store), and on AWS/Azure the
  load-balancer controller. No access keys exist.
- Only the gateway can be reached from outside. NetworkPolicies let each other service be reached
  only by the ones that call it.
- One public host, for example `commerce.example.com`, leads through the Kubernetes Gateway API to
  the gateway, which serves the console and the API. Keycloak gets its own host, for example
  `sso.example.com`.
- The model key is read by the AI gateway only; the agents never see it.

## Before you start (all clouds)

Tools (versions at the time of writing; newer minor versions are fine):

| Tool | Version | Used for |
|---|---|---|
| Terraform | 1.9 or later (1.17 is current) | infrastructure |
| kubectl | within one minor version of the cluster (1.37) | cluster access |
| Helm | 3.16 or later | chart installs |
| Docker with buildx | 27 or later | building `linux/amd64` images (also on Apple silicon) |
| psql (optional) | 16 or later | database checks; the guide uses a throwaway pod instead |
| jq, openssl, curl | any | helper commands |

Decide up front:

- **Environment name** (`environment` in Terraform, default `dev`) and **project name**
  (`project_name`, default `commerce`). Secret names, registry paths and service-account names in
  the values files assume the defaults; change both sides together.
- **Two DNS names** you control: one for the console and API (`commerce.example.com` below) and
  one for Keycloak (`sso.example.com`). Replace them everywhere.
- **Model provider.** The cloud values files use the OpenAI API for the LLM through the AI gateway
  (key stored in the secret store) and open sentence-transformers embeddings inside the pod. Self-hosting the LLM
  with vLLM needs a GPU node and GPU quota; see [Enable vLLM](#enable-vllm-on-the-gpu-node).
- **Production hardening.** The defaults build a small development environment. For anything you
  care about set `deletion_protection = true`, use multi-AZ / zone-redundant databases, restrict
  the Kubernetes API to your IP range, and keep Terraform state in the remote backend (it contains
  the generated passwords).

Your copies of the values files (`my-values-<cloud>.yaml` below) hold no secrets, only endpoints
and ids; keep them out of Git unless you mean to version them. `deploy/terraform/.gitignore`
already keeps `terraform.tfvars`, state files and plans out of Git.

Always work from the repository root:

```bash
cd my-projects/e-commerce/commerce-disruption-platform
```

---

## AWS (EKS)

Terraform: [`deploy/terraform/aws`](../deploy/terraform/aws/) · Helm values:
[`values-aws.yaml`](../deploy/helm/commerce-platform/values-aws.yaml)

### 1. Prerequisites

- **AWS CLI v2**, signed in (`aws sso login` or `aws configure`) to the target account.
- **Permissions.** The first apply creates VPCs, EKS, IAM roles and policies, RDS, ElastiCache,
  MSK, Secrets Manager, ECR and S3. Use an administrator role for the first run, then narrow it.
  The identity that runs `terraform apply` becomes cluster admin through an EKS access entry.
- **Quotas.** Check *EC2 > Limits* for "Running On-Demand Standard instances" (2 x `m7i.large`
  needs 4 vCPUs) and, for vLLM, **"Running On-Demand G and VT instances"**: `g6.xlarge` needs
  4 vCPUs, and new accounts often start at 0. Request the increase days before you need it.
- **Region.** Default `eu-west-1`. Check that it offers MSK Serverless and `g6` instances.

### 2. Remote state

Create a private, versioned S3 bucket once (commands are in
[`backend.tf`](../deploy/terraform/aws/backend.tf)), uncomment the `backend "s3"` block, and put
your bucket name in it.

### 3. Plan and apply (costs money)

```bash
cd deploy/terraform/aws
cp terraform.tfvars.example terraform.tfvars   # edit: region, your IP in cluster_endpoint_public_access_cidrs
terraform init
terraform plan -out tfplan
terraform apply tfplan                         # about 20-30 minutes
terraform output                               # keep this; the values file needs it
cd ../../..
```

### 4. Get kubeconfig

```bash
$(terraform -chdir=deploy/terraform/aws output -raw kubeconfig_command)
kubectl get nodes -L commerce.io/pool
```

### 5. Install cluster add-ons

AWS Load Balancer Controller (its IAM role is already bound to the service account through Pod
Identity, so the service account needs no annotation). `defaultTargetType=ip` sends traffic straight
to the pods: our services have no node port, and the network policy admits the load balancer's own
addresses:

```bash
TF="terraform -chdir=deploy/terraform/aws output -raw"
LBC=3.8.0   # one release for the controller and its definitions below
helm repo add eks https://aws.github.io/eks-charts
helm repo add external-secrets https://charts.external-secrets.io
helm repo update

helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller \
  -n kube-system --version "$LBC" \
  --set clusterName="$($TF cluster_name)" \
  --set region="$($TF region)" \
  --set vpcId="$($TF vpc_id)" \
  --set defaultTargetType=ip \
  --set serviceAccount.create=true \
  --set serviceAccount.name=aws-load-balancer-controller
```

External Secrets Operator (its role reads only this environment's secrets):

```bash
helm upgrade --install external-secrets external-secrets/external-secrets \
  -n external-secrets --create-namespace --wait
```

The public address uses the Kubernetes Gateway API. Install its definitions and those of the
controller, turn it on in the controller, then create the class `aws-alb` that `values-aws.yaml` names:

```bash
kubectl apply --server-side -f https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.6.0/standard-install.yaml
kubectl apply -f "https://raw.githubusercontent.com/kubernetes-sigs/aws-load-balancer-controller/v$LBC/config/crd/gateway/gateway-crds.yaml"
helm upgrade aws-load-balancer-controller eks/aws-load-balancer-controller \
  -n kube-system --version "$LBC" --reuse-values \
  --set controllerConfig.featureGates.ALBGatewayAPI=true
kubectl apply -f - <<'EOF'
apiVersion: gateway.networking.k8s.io/v1
kind: GatewayClass
metadata: {name: aws-alb}
spec: {controllerName: gateway.k8s.aws/alb}
EOF
```

Then install the [AI gateway](#ai-gateway).

`metrics-server` is installed by Terraform as an EKS add-on. The NVIDIA device plugin is needed
only with the GPU node group, see [Enable vLLM](#enable-vllm-on-the-gpu-node).

### 6. Set the secret values you own

Terraform generated the database password, the client secret `service-client-secret` and the Keycloak admin password. Only the
OpenAI key is yours to set (read it without echoing it into your shell history):

```bash
read -rs OPENAI_API_KEY
aws secretsmanager put-secret-value \
  --secret-id commerce/dev/openai-api-key --secret-string "$OPENAI_API_KEY"
unset OPENAI_API_KEY
```

With vLLM plus Hugging Face embeddings no OpenAI key is needed: store the word `unused` instead,
because the ExternalSecret expects every key to exist.

### 7. Build and push the images

```bash
REGISTRY=$($TF registry_url)          # <account>.dkr.ecr.<region>.amazonaws.com
aws ecr get-login-password --region "$($TF region)" \
  | docker login --username AWS --password-stdin "$REGISTRY"
export IMAGE_PREFIX="$REGISTRY/commerce" TAG=0.2.0
```

Then run [Build and push the images](#build-and-push-the-images). ECR tags are immutable: use a new
`TAG` for every build.

### 8. Databases and Kafka topics

RDS creates only the `commerce` database. Create `mlflow` and `keycloak` as in
[Create the extra databases](#create-the-extra-databases), with `DB_HOST=$($TF db_endpoint)` and
`DB_PASSWORD` from [Read the database password](#read-the-database-password).

MSK Serverless accepts only IAM authentication. The API and the investigation worker sign in with
their Pod Identity roles, and `values-aws.yaml` has the settings. The API creates the topics when it
starts, so there is nothing to do for Kafka.

### 9. Keycloak and Qdrant

Follow [Keycloak](#keycloak-with-the-keycloak-operator) and [Qdrant](#qdrant). Give Keycloak a
Gateway and an HTTPRoute of its own on the same class (`aws-alb`), and a `LoadBalancerConfiguration`
like the one in step 10 in its own namespace. The ALB asks for `/` and wants a 200, but Keycloak answers
there with a redirect, so name another path:

```bash
kubectl apply -f - <<'EOF'
apiVersion: gateway.k8s.aws/v1beta1
kind: TargetGroupConfiguration
metadata: {name: keycloak, namespace: keycloak}
spec:
  targetReference: {kind: Service, name: keycloak-service}
  defaultConfiguration:
    targetType: ip
    healthCheckConfig: {healthCheckProtocol: HTTP, healthCheckPath: /realms/master}
EOF
```

### 10. Install the platform

The load balancer takes its certificate from ACM, not from a Kubernetes Secret, so request one for both
names first:

```bash
aws acm request-certificate --region "$($TF region)" --domain-name commerce.example.com \
  --subject-alternative-names sso.example.com --validation-method DNS
```

Add the CNAME records ACM shows (Route 53 can add them for you in the console), and wait for the status
`ISSUED`. Then name the certificate in the `LoadBalancerConfiguration` that the chart's Gateway refers to
(`publicRoute.parametersRef`). Without `internet-facing` the address would be reachable inside the VPC only:

```bash
kubectl apply -f - <<'EOF'
apiVersion: gateway.k8s.aws/v1beta1
kind: LoadBalancerConfiguration
metadata: {name: commerce-platform, namespace: commerce}
spec:
  scheme: internet-facing
  listenerConfigurations:
    - protocolPort: HTTPS:443
      defaultCertificate: <certificate ARN>
EOF
```

Copy the values file and replace every `<placeholder>` with the matching `terraform output`
(registry URL, DB endpoint, Redis URL, Kafka bootstrap servers, MLflow bucket, Region). Then:

```bash
cp deploy/helm/commerce-platform/values-aws.yaml my-values-aws.yaml   # edit placeholders
helm upgrade --install commerce-platform deploy/helm/commerce-platform \
  -n commerce --create-namespace -f my-values-aws.yaml
kubectl -n commerce get externalsecret,secret commerce-secrets
kubectl -n commerce rollout status deploy/commerce-platform-api-java --timeout=5m
```

### 11. DNS and TLS

1. The certificate is in place since step 10.
2. Get the ALB host name: `kubectl -n commerce get gateway commerce-platform`.
3. In Route 53 (or your DNS provider) create an alias/CNAME `commerce.example.com` to that ALB,
   and the same for Keycloak. ExternalDNS can automate this later.
4. Optional: attach an AWS WAF web ACL in the same `LoadBalancerConfiguration` (`wafV2.webACL`).

### 12. Verify, observe, then tear down

- Run [Verify the deployment](#verify-the-deployment).
- Observability: see [Observability](#observability) (ADOT collector to X-Ray / CloudWatch and
  Amazon Managed Service for Prometheus).
- Tear down: [Tear down](#tear-down). On AWS, also delete the Gateway first so the controller
  removes the ALB, which Terraform does not own.

---

## Azure (AKS)

Terraform: [`deploy/terraform/azure`](../deploy/terraform/azure/) · Helm values:
[`values-azure.yaml`](../deploy/helm/commerce-platform/values-azure.yaml)

### 1. Prerequisites

- **Azure CLI** (current), signed in with `az login`, and `az account set --subscription <id>`.
- **kubelogin** (`az aks install-cli` installs kubectl and kubelogin). The cluster uses Entra ID
  sign-in with Azure RBAC and has local accounts disabled.
- **Permissions.** *Owner* on the subscription (or *Contributor* plus *User Access
  Administrator*): Terraform creates role assignments for workload identities, AcrPull, Key Vault
  and the AKS admin role for you.
- **Resource providers.** AzureRM 5.x registers only the providers listed in
  [`main.tf`](../deploy/terraform/azure/main.tf), which needs permission to register them. If that
  is not allowed, ask an administrator to run `az provider register -n <namespace>` for each.
- **Quotas.** *Standard DSv5 Family vCPUs* (2 x `Standard_D4s_v5` = 8 vCPUs) and, for vLLM,
  **Standard NCASv3_T4 Family vCPUs** (`Standard_NC4as_T4_v3` needs 4). GPU quota is often 0 by
  default; request it under *Quotas* in the portal.
- **Region.** Default `westeurope`. Check that it offers Azure Managed Redis, Application Gateway
  for Containers and your GPU size.

### 2. Remote state

Create the state storage account once (commands in
[`backend.tf`](../deploy/terraform/azure/backend.tf)), grant yourself *Storage Blob Data
Contributor* on it, and uncomment the `backend "azurerm"` block.

### 3. Plan and apply (costs money)

```bash
cd deploy/terraform/azure
cp terraform.tfvars.example terraform.tfvars   # edit: subscription_id, location, your IP range
terraform init
terraform plan -out tfplan
terraform apply tfplan                         # about 20-30 minutes
terraform output
cd ../../..
```

Role assignments can take a few minutes to take effect. If the first apply fails while writing
Key Vault secrets (403), wait two minutes and run `terraform apply` again.

### 4. Get kubeconfig

```bash
TF="terraform -chdir=deploy/terraform/azure output -raw"
$($TF kubeconfig_command)
kubelogin convert-kubeconfig -l azurecli
kubectl get nodes -L commerce.io/pool
```

### 5. Install cluster add-ons

Application Gateway for Containers is Microsoft's current managed L7 load balancer for AKS (the
NGINX-based application routing add-on stopped getting security fixes in November 2026). Install
its ALB controller with the managed identity Terraform created (federated with
`azure-alb-system/alb-controller-sa`), then let it provision the gateway in the delegated subnet:

```bash
ALB_CLIENT_ID=$(terraform -chdir=deploy/terraform/azure output -json workload_identity_client_ids | jq -r '."alb-controller"')
helm upgrade --install alb-controller oci://mcr.microsoft.com/application-lb/charts/alb-controller \
  --namespace azure-alb-system --create-namespace \
  --version <current, e.g. 1.12.x> \
  --set albController.namespace=azure-alb-system \
  --set albController.podIdentity.clientID="$ALB_CLIENT_ID"

kubectl create namespace alb-infra
kubectl apply -f - <<EOF
apiVersion: alb.networking.azure.io/v1
kind: ApplicationLoadBalancer
metadata:
  name: commerce-alb
  namespace: alb-infra
spec:
  associations:
    - $($TF alb_subnet_id)
EOF
kubectl -n alb-infra get applicationloadbalancer commerce-alb -w   # wait for Deployment: True
```

External Secrets Operator, with its workload identity:

```bash
ESO_CLIENT_ID=$(terraform -chdir=deploy/terraform/azure output -json workload_identity_client_ids | jq -r '."external-secrets"')
helm repo add external-secrets https://charts.external-secrets.io
helm repo add jetstack https://charts.jetstack.io
helm repo update
helm upgrade --install external-secrets external-secrets/external-secrets \
  -n external-secrets --create-namespace --wait \
  --set-string serviceAccount.annotations."azure\.workload\.identity/client-id"="$ESO_CLIENT_ID" \
  --set-string podLabels."azure\.workload\.identity/use"=true
```

cert-manager for Let's Encrypt certificates (Application Gateway for Containers terminates TLS
with the Kubernetes Secret cert-manager writes). Let's Encrypt checks each name over port 80, which
`publicRoute.tls.httpListener: true` opens for that alone. With no `parentRefs` in the issuer, cert-manager
1.20 or later uses the Gateway that asks for the certificate, so one issuer serves the platform and Keycloak:

```bash
helm upgrade --install cert-manager jetstack/cert-manager \
  -n cert-manager --create-namespace --set crds.enabled=true --set config.enableGatewayAPI=true --wait
kubectl apply -f - <<'EOF'
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: you@example.com
    privateKeySecretRef:
      name: letsencrypt-account
    solvers:
      - http01:
          gatewayHTTPRoute: {}
EOF
```

Then install the [AI gateway](#ai-gateway). AKS already runs metrics-server. The NVIDIA device plugin is needed only with the GPU pool.

### 6. Set the secret values you own

Terraform created `openai-api-key` with the placeholder `replace-me` and ignores later changes:

```bash
KV=$($TF key_vault_name)
read -rs OPENAI_API_KEY
az keyvault secret set --vault-name "$KV" --name openai-api-key --value "$OPENAI_API_KEY" -o none
unset OPENAI_API_KEY
```

You need *Key Vault Secrets Officer* on the vault, which Terraform granted to whoever ran it.
`redis-url` (Managed Redis key) and the `kafka-sasl-…` secrets (Event Hubs connection string) were
written by Terraform.

### 7. Build and push the images

```bash
az acr login --name "$($TF registry_name)"
export IMAGE_PREFIX="$($TF registry_url)/commerce" TAG=0.2.0
```

Then run [Build and push the images](#build-and-push-the-images). AKS pulls with its kubelet
identity (AcrPull); no pull secret is needed.

### 8. Databases and Kafka topics

Terraform created the `commerce`, `mlflow` and `keycloak` databases and an event hub for each of the
five topics and their dead-letter topics. Nothing to do.

### 9. Keycloak and Qdrant

Follow [Keycloak](#keycloak-with-the-keycloak-operator) and [Qdrant](#qdrant). Give Keycloak an
HTTPRoute and a Gateway of its own, with the `alb.networking.azure.io/alb-name`, `alb-namespace` and
`cert-manager.io/cluster-issuer` annotations from `values-azure.yaml` and listeners on ports 443 and 80.
The Keycloak resource's `db.host` is `$($TF db_endpoint)`.

### 10. Install the platform

Copy the values file and fill in the placeholders: registry URL, DB endpoint, Kafka bootstrap
servers, Key Vault URI, storage account, and the client ids from
`terraform output workload_identity_client_ids` (`api-java`, `agent-service`, `mlflow`).

```bash
cp deploy/helm/commerce-platform/values-azure.yaml my-values-azure.yaml   # edit placeholders
helm upgrade --install commerce-platform deploy/helm/commerce-platform \
  -n commerce --create-namespace -f my-values-azure.yaml
kubectl -n commerce get externalsecret commerce-secrets
kubectl -n commerce rollout status deploy/commerce-platform-api-java --timeout=5m
```

Application Gateway for Containers checks its targets at `/`, which is the console behind our
gateway, so it needs no health policy. To check the gateway's own readiness instead, install with
`--set networkPolicy.healthPort=true` and add:

```bash
kubectl apply -f - <<'EOF'
apiVersion: alb.networking.azure.io/v1
kind: HealthCheckPolicy
metadata:
  name: gateway
  namespace: commerce
spec:
  targetRef:
    group: ""
    kind: Service
    name: commerce-platform-gateway
    namespace: commerce
  default:
    interval: 10s
    timeout: 3s
    healthyThreshold: 1
    unhealthyThreshold: 3
    port: 9080
    http:
      path: /actuator/health/readiness
      match:
        statusCodes:
          - start: 200
            end: 299
EOF
```

### 11. DNS and TLS

1. `kubectl -n commerce get gateway commerce-platform` shows the public FQDN
   (`*.alb.azure.com`).
2. In Azure DNS (or your provider) create a CNAME `commerce.example.com` to that FQDN, and the
   same for `sso.example.com`.
3. cert-manager completes the HTTP-01 challenge and writes `commerce-tls`; check with
   `kubectl -n commerce get certificate`.
4. Optional: a WAF policy on Application Gateway for Containers, or Azure Front Door with WAF in
   front of it.

### 12. Verify, observe, then tear down

- Run [Verify the deployment](#verify-the-deployment).
- Observability: [Observability](#observability) (Application Insights, Azure Monitor managed
  Prometheus, Azure Managed Grafana).
- Tear down: [Tear down](#tear-down). Delete the `ApplicationLoadBalancer` resource and wait until
  the gateway is gone before `terraform destroy`, because it lives in the delegated subnet.

---

## Google Cloud (GKE)

Terraform: [`deploy/terraform/gcp`](../deploy/terraform/gcp/) · Helm values:
[`values-gcp.yaml`](../deploy/helm/commerce-platform/values-gcp.yaml)

### 1. Prerequisites

- **gcloud CLI** (current) with the `gke-gcloud-auth-plugin` component
  (`gcloud components install gke-gcloud-auth-plugin`), signed in with
  `gcloud auth login` and `gcloud auth application-default login` (Terraform uses the latter).
- **A project with billing enabled.** Terraform enables the APIs it needs.
- **Permissions.** *Owner* on the project for the first run (it creates service accounts, IAM
  bindings, a VPC peering and a service connection policy), then narrow it.
- **Quotas.** *CPUS* in the region for the node pool and, for vLLM, **NVIDIA_L4_GPUS** in the
  region (and *GPUS_ALL_REGIONS*). L4 quota is often 0 by default; request it under
  *IAM & Admin > Quotas*. Check which zones offer L4 (`gcloud compute accelerator-types list
  --filter=name=nvidia-l4`) and put one of them in `gpu_zones`.
- **Region.** Default `europe-west4`. Check that it offers Managed Service for Apache Kafka,
  Memorystore for Valkey and L4 GPUs.

### 2. Remote state

Create a private, versioned GCS bucket once (commands in
[`backend.tf`](../deploy/terraform/gcp/backend.tf)) and uncomment the `backend "gcs"` block.

### 3. Plan and apply (costs money)

```bash
cd deploy/terraform/gcp
cp terraform.tfvars.example terraform.tfvars   # edit: project_id, region, zones, your IP range
terraform init
terraform plan -out tfplan
terraform apply tfplan                         # about 25-40 minutes (Managed Kafka is the slowest)
terraform output
cd ../../..
```

### 4. Get kubeconfig

```bash
TF="terraform -chdir=deploy/terraform/gcp output -raw"
$($TF kubeconfig_command)
kubectl get nodes -L commerce.io/pool
```

### 5. Install cluster add-ons

GKE already provides the Gateway API controller (external Application Load Balancer),
metrics-server, Managed Service for Prometheus collection and, on GPU nodes, the NVIDIA driver
and device plugin. External Secrets Operator and the [AI gateway](#ai-gateway) are missing:

```bash
ESO_SA=$(terraform -chdir=deploy/terraform/gcp output -json workload_service_accounts | jq -r '."external-secrets"')
helm repo add external-secrets https://charts.external-secrets.io
helm repo update
helm upgrade --install external-secrets external-secrets/external-secrets \
  -n external-secrets --create-namespace --wait \
  --set-string serviceAccount.annotations."iam\.gke\.io/gcp-service-account"="$ESO_SA"
```

### 6. Set the secret values you own

The OpenAI key secret exists without a version. Add one:

```bash
read -rs OPENAI_API_KEY
printf '%s' "$OPENAI_API_KEY" | gcloud secrets versions add commerce-dev-openai-api-key --data-file=-
unset OPENAI_API_KEY
```

### 7. Build and push the images

```bash
gcloud auth configure-docker "$($TF region)-docker.pkg.dev"
export IMAGE_PREFIX="$($TF registry_url)" TAG=0.2.0
```

Then run [Build and push the images](#build-and-push-the-images). Note that on GCP the images
live directly under the repository (`.../commerce/api`), which `IMAGE_PREFIX` already
includes. Tags are immutable.

### 8. Databases and Kafka topics

Terraform created the `commerce`, `mlflow` and `keycloak` databases and all Kafka topics.
Nothing to do.

**Event intake on Managed Kafka.** Managed Kafka authenticates with Google credentials. Through
Workload Identity the API uses SASL/OAUTHBEARER with Google's login handler,
`com.google.cloud.hosted.kafka:managed-kafka-auth-login-handler` 1.0.7, which the API already ships.
`values-gcp.yaml` sets `SASL_SSL`, `OAUTHBEARER` and the callback handler with
`apiJava.eventsEnabled: true`; the investigation worker uses the same identity with `GCP_IAM`. Google's Managed Kafka documentation asks for the Kubernetes service account annotation
`iam.gke.io/return-principal-id-as-email: "true"` with Workload Identity (GKE 1.31.1 or later);
`values-gcp.yaml` sets it on `commerce-api`.

### 9. Keycloak and Qdrant

Follow [Keycloak](#keycloak-with-the-keycloak-operator) and [Qdrant](#qdrant). For Keycloak on
GKE reserve a second global static IP (`gcloud compute addresses create commerce-sso --global`),
and give it a Gateway of its own with that address and the same certificate map (step 10). Google's load
balancer asks for `/` and wants a 200, but Keycloak answers there with a redirect, so name another path:

```bash
kubectl apply -f - <<'EOF'
apiVersion: networking.gke.io/v1
kind: HealthCheckPolicy
metadata: {name: keycloak, namespace: keycloak}
spec:
  targetRef: {group: "", kind: Service, name: keycloak-service}
  default:
    config:
      type: HTTP
      httpHealthCheck: {portSpecification: USE_SERVING_PORT, requestPath: /realms/master}
EOF
```

### 10. Install the platform

The load balancer takes its certificates from Certificate Manager, through the map that `values-gcp.yaml`
names in the annotation `networking.gke.io/certmap`. Create it first, with one certificate for each name:

```bash
gcloud certificate-manager maps create commerce-map
for name in commerce sso; do
  gcloud certificate-manager certificates create "$name-cert" --domains="$name.example.com"
  gcloud certificate-manager maps entries create "$name-entry" --map=commerce-map \
    --certificates="$name-cert" --hostname="$name.example.com"
done
```

Fill in the placeholders in a copy of `values-gcp.yaml`: project id, registry URL, DB private
IP, Valkey endpoint, Kafka bootstrap address, MLflow bucket, static IP name, and the Google
service accounts from `terraform output workload_service_accounts`.

```bash
cp deploy/helm/commerce-platform/values-gcp.yaml my-values-gcp.yaml   # edit placeholders
helm upgrade --install commerce-platform deploy/helm/commerce-platform \
  -n commerce --create-namespace -f my-values-gcp.yaml
kubectl -n commerce get externalsecret commerce-secrets
kubectl -n commerce rollout status deploy/commerce-platform-api-java --timeout=5m
```

Google's load balancer ends every answer after 30 seconds unless told otherwise, and the live progress of
an investigation can take ten minutes. Our own gateway limits all other calls, so give the load balancer
more time:

```bash
kubectl apply -f - <<'EOF'
apiVersion: networking.gke.io/v1
kind: GCPBackendPolicy
metadata: {name: gateway, namespace: commerce}
spec:
  default: {timeoutSec: 720}
  targetRef: {group: "", kind: Service, name: commerce-platform-gateway}
EOF
```

### 11. DNS and TLS

1. `terraform output public_static_ip` is the address to publish. Create an A record
   `commerce.example.com` pointing to it in Cloud DNS (or your provider), and one for
   `sso.example.com` pointing to the second static IP.
2. TLS: Google issues the certificates of step 10 once the names lead to the load balancers, which can
   take a while. `gcloud certificate-manager certificates list` shows when they are active.
   To use a Kubernetes Secret with cert-manager instead, remove the annotation (Google refuses both
   together) and set `publicRoute.tls` to `{enabled: true, secretName: commerce-tls, httpListener: true}`.
3. Optional: a Cloud Armor security policy in the same `GCPBackendPolicy`.

### 12. Verify, observe, then tear down

- Run [Verify the deployment](#verify-the-deployment).
- Observability: [Observability](#observability) (Cloud Trace, Managed Service for Prometheus,
  Cloud Monitoring).
- Tear down: [Tear down](#tear-down). With `deletion_protection = true` set it to `false` and
  apply once before destroying.

---

## Shared steps

### Build and push the images

Run from the repository root after the cloud-specific `docker login` that sets `IMAGE_PREFIX`
and `TAG`. Clusters run `linux/amd64` nodes, so build for that platform:

```bash
build() { docker buildx build --platform linux/amd64 --push "$@"; }
build -t "$IMAGE_PREFIX/gateway:$TAG" services/gateway-java
build -t "$IMAGE_PREFIX/api:$TAG" services/api-java
# INSTALL_ML=true adds sentence-transformers, the zero-shot triage model runtime and MLflow.
build --build-arg INSTALL_ML=true -t "$IMAGE_PREFIX/agents:$TAG" services/agents
build -t "$IMAGE_PREFIX/console:$TAG" frontend
# MLflow server with the PostgreSQL driver and cloud storage SDKs.
build -t "$IMAGE_PREFIX/mlflow:3.19.0" deploy/mlflow
```

The console reads its sign-in address when it starts (`frontend.oidcUrl`), so one image fits every
environment.

Use the same tags in your values file. In CI, push from GitHub Actions with OIDC federation
instead of long-lived keys (see the table at the end).

### Read the database password

Some steps below need the generated database password in your shell. Read it from the secret
store (it never appears in Terraform outputs):

```bash
# AWS
DB_PASSWORD=$(aws secretsmanager get-secret-value --secret-id commerce/dev/database-password --query SecretString --output text)
# Azure
DB_PASSWORD=$(az keyvault secret show --vault-name "$(terraform -chdir=deploy/terraform/azure output -raw key_vault_name)" --name database-password --query value -o tsv)
# Google Cloud
DB_PASSWORD=$(gcloud secrets versions access latest --secret=commerce-dev-database-password)
```

Run `unset DB_PASSWORD` when you are done.

### Create the extra databases

Only needed on AWS (Terraform creates them on Azure and GCP). The database is private, so run a
throwaway client pod inside the cluster, with the password in a temporary Secret:

```bash
kubectl create namespace commerce --dry-run=client -o yaml | kubectl apply -f -
kubectl -n commerce create secret generic psql-tmp --from-literal=PGPASSWORD="$DB_PASSWORD"
kubectl -n commerce run psql --rm -it --restart=Never --image=postgres:17-alpine \
  --overrides='{"spec":{"containers":[{"name":"psql","image":"postgres:17-alpine","stdin":true,"tty":true,"envFrom":[{"secretRef":{"name":"psql-tmp"}}],"env":[{"name":"PGHOST","value":"'"$DB_HOST"'"},{"name":"PGUSER","value":"commerce"},{"name":"PGDATABASE","value":"commerce"},{"name":"PGSSLMODE","value":"require"}],"command":["sh","-c","psql -c \"CREATE DATABASE mlflow\" && psql -c \"CREATE DATABASE keycloak\""]}]}}'
kubectl -n commerce delete secret psql-tmp
```

### Keycloak with the Keycloak Operator

Recommended: run Keycloak with the official operator and the official `quay.io/keycloak` image,
backed by the `keycloak` database on the same PostgreSQL server. This keeps the realm, roles and
the `tenant_id` claim exactly as the platform expects. (Trade-offs against a managed identity
provider are [below](#keycloak-or-a-managed-identity-provider).)

1. Install the operator (version 26.8.3 was current when this was written):

   ```bash
   kubectl create namespace keycloak
   kubectl -n keycloak apply -k 'github.com/keycloak/keycloak-k8s-resources/kubernetes?ref=26.8.3'
   ```

2. Database credentials for Keycloak (same user and password as the platform, see
   [Read the database password](#read-the-database-password)):

   ```bash
   kubectl -n keycloak create secret generic keycloak-db \
     --from-literal=username=commerce --from-literal=password="$DB_PASSWORD"
   ```

   Better: a second `ExternalSecret` in the `keycloak` namespace that reads the same
   `database-password` secret from the store.

3. The Keycloak resource. TLS ends at the cloud load balancer, so Keycloak listens on HTTP inside
   the cluster and trusts the proxy's `X-Forwarded-*` headers. The operator's service is
   `keycloak-service`, which the values files use for `jwkSetUri`:

   ```yaml
   apiVersion: k8s.keycloak.org/v2beta1
   kind: Keycloak
   metadata:
     name: keycloak
     namespace: keycloak
   spec:
     instances: 2
     db:
       vendor: postgres
       host: <db endpoint>
       database: keycloak
       usernameSecret: {name: keycloak-db, key: username}
       passwordSecret: {name: keycloak-db, key: password}
     http:
       httpEnabled: true
     hostname:
       hostname: https://sso.example.com
     proxy:
       headers: xforwarded
     ingress:
       enabled: false   # sso.example.com gets an HTTPRoute, see below
   ```

   Create a Gateway and an HTTPRoute for `sso.example.com` that lead to `keycloak-service` port 8080,
   with the same class and annotations as the platform's on that cloud.

4. Import the realm. Start from [`infra/keycloak/commerce-realm.json`](../infra/keycloak/commerce-realm.json)
   and change it first: **remove the `users` block** (it holds local demo passwords), replace the
   secret of the `commerce-api` client with the one in the secret store (`service-client-secret`), set the
   `commerce-console` client's `redirectUris` to `https://commerce.example.com/*` and
   `webOrigins` to `https://commerce.example.com`, and set `sslRequired` to `external`. Then wrap
   it in a `KeycloakRealmImport` resource (`spec.keycloakCRName: keycloak`, `spec.realm:` the
   JSON as YAML) and apply it. Create real users in the admin console; give each the realm roles
   (`OPS_ANALYST`, `APPROVER`, ...) and, if you need more than one tenant, replace the hard-coded
   `tenant_id` mapper with a user-attribute mapper.

5. The operator's initial admin is in the Secret `keycloak-initial-admin`. Sign in once, create
   a permanent admin (or use the generated `keycloak-admin-password` from the secret store), and
   delete the temporary one.

### Qdrant

Two options:

- **Qdrant Cloud** (managed): create a cluster in the same cloud and region (Qdrant Cloud can be
  paid through the AWS, Azure and Google Cloud marketplaces), restrict it to your NAT egress IP,
  and set `config.qdrantUrl` to its URL. The agent service would also need the API key; add it
  as an extra secret and environment variable when you choose this.
- **Self-hosted** with the official chart (what the values files assume):

  ```bash
  helm repo add qdrant https://qdrant.github.io/qdrant-helm
  helm upgrade --install qdrant qdrant/qdrant -n qdrant --create-namespace \
    --set image.tag=v1.20.4 --set persistence.size=20Gi
  ```

  The service is `qdrant.qdrant.svc.cluster.local:6333`. The persistent volume uses the cluster's
  default storage class (gp3 / managed-csi / standard-rwo). Production: 3 replicas and snapshots
  to object storage.

The collection is created on first start. Its vector size must match `ai.embedding.dimension` (384
for the sentence-transformers model in the values files). When you switch the embedding model, set
a new `ai.collection` too, because vectors of different models must not mix.

### AI gateway

All model calls go through Envoy AI Gateway, which holds the keys and counts tokens. The cloud values
use its controller (`aiGateway.mode: controller`), which needs Envoy Gateway:

```bash
helm upgrade --install eg oci://docker.io/envoyproxy/gateway-helm --version v1.10.1 \
  -n envoy-gateway-system --create-namespace --wait \
  -f https://raw.githubusercontent.com/envoyproxy/ai-gateway/v1.3.0/manifests/envoy-gateway-values.yaml
helm upgrade --install aieg-crd oci://docker.io/envoyproxy/ai-gateway-crds-helm --version v1.3.0 \
  -n envoy-ai-gateway-system --create-namespace
helm upgrade --install aieg oci://docker.io/envoyproxy/ai-gateway-helm --version v1.3.0 \
  -n envoy-ai-gateway-system --create-namespace --wait
kubectl apply -f - <<'EOF'
apiVersion: gateway.networking.k8s.io/v1
kind: GatewayClass
metadata: {name: envoy-ai-gateway}
spec: {controllerName: gateway.envoyproxy.io/gatewayclass-controller}
EOF
```

For a small cluster, `aiGateway.mode: standalone` runs everything in one pod of the chart instead.

### Enable vLLM on the GPU node

1. Terraform: `enable_gpu_pool = true` and `terraform apply` **(costs money; GPU hours are the
   largest item in this whole setup)**.
2. Device plugin (AWS and Azure; GKE installs its own):

   ```bash
   helm repo add nvdp https://nvidia.github.io/k8s-device-plugin && helm repo update
   helm upgrade --install nvdp nvdp/nvidia-device-plugin \
     -n nvidia-device-plugin --create-namespace --version <current release>
   kubectl get nodes -l commerce.io/pool=gpu \
     -o custom-columns='NAME:.metadata.name,GPUS:.status.allocatable.nvidia\.com/gpu'
   ```

   The chart tolerates the `nvidia.com/gpu` taint and selects nodes labelled
   `nvidia.com/gpu.present=true`, which Terraform sets on the GPU pools. On AKS you can instead
   set `gpu_driver = "None"` and use the NVIDIA GPU Operator.
3. Helm values:

   ```yaml
   vllm:
     enabled: true          # runs vllm/vllm-openai:v0.35.0 with one GPU
   ai:
     llm:
       provider: vllm       # the address defaults to the in-release service
       model: Qwen/Qwen2.5-7B-Instruct    # must equal vllm.servedModelName (or vllm.model)
       backupModel: ""      # or keep agent-backup, which still needs a key
   ```

   On Azure the T4 has 16 GB and no bfloat16, so `values-azure.yaml` loads the 4-bit AWQ build
   under the same served name. With vLLM, no backup model and Hugging Face embeddings, no OpenAI key is
   needed.
4. The first start downloads about 15 GB of weights; the startup probe allows 20 minutes.
   Follow with `kubectl -n commerce logs deploy/commerce-platform-vllm -f`.
5. Scale the GPU pool back to 0 when you are not using it (set `vllm.enabled: false`, then the
   autoscaler removes the idle node; on EKS also set the desired size to 0 in the console or with
   `aws eks update-nodegroup-config`).

Managed alternative: Amazon Bedrock, Azure OpenAI models in Microsoft Foundry, or Gemini models
in Gemini Enterprise Agent Platform (formerly Vertex AI). The AI gateway can translate to them with a
backend of that provider's kind; the chart renders only OpenAI-compatible ones today. The Terraform
variables `enable_bedrock_access` (AWS) and `enable_vertex_ai_access` (GCP) grant the agent's
identity the permission.

### MLflow

The chart's MLflow server (`mlflow.enabled: true`) keeps runs and the model registry in the
`mlflow` database and proxies artifacts to the bucket/container with its workload identity
(`--serve-artifacts`), so clients only need `MLFLOW_TRACKING_URI`, which the chart sets.

The weekly learning job (`jobs.learning`) trains the risk model and the forecaster on closed cases. It
marks a version as `champion` only when it beats the one in use. Once a champion exists, set
`ai.riskModelUri: models:/commerce-risk-model@champion` and
`ai.forecastModelUri: models:/commerce-forecast-model@champion`. Until then the built-in models serve.

Network policies admit only the agents and the jobs to MLflow; `kubectl port-forward` goes through
the kubelet and still works for its pages.

Managed alternatives: Amazon SageMaker AI with MLflow (serverless MLflow Apps), Azure Machine
Learning (MLflow-compatible tracking and registry), and Gemini Enterprise Agent Platform
Experiments and Model Registry; see the table below.

### Verify the deployment

```bash
# 1. Pods and the synced Secret
kubectl -n commerce get pods,externalsecret
# 2. The gateway, without the load balancer. Another pod could not reach it: the network policy refuses it
kubectl -n commerce port-forward svc/commerce-platform-gateway 8088:8088 & sleep 3
curl -fsS -o /dev/null -w '%{http_code}\n' http://localhost:8088/; kill $!
kubectl -n commerce exec deploy/commerce-platform-agent-service -- \
  python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/health/ready').read())"
# 3. Through the load balancer
curl -fsS https://commerce.example.com/ -o /dev/null -w '%{http_code}\n'         # 200
curl -sS  https://commerce.example.com/api/v1/cases -o /dev/null -w '%{http_code}\n'  # 401 without a token
```

4. **Sign in.** Open `https://commerce.example.com`, sign in as a user with `OPS_ANALYST`,
   create a case and run an investigation; sign in as a second user with `APPROVER` and record a
   decision. [`deploy/kind/check_cluster.py`](../deploy/kind/check_cluster.py) shows the same steps as a script.
5. **Post a test event** with a Kafka client pod on the cloud's
   auth settings from [Kafka authentication by cloud](#kafka-authentication-by-cloud):

   ```bash
   echo '{"schemaVersion":1,"eventId":"cloud-1","tenantId":"demo-retail","source":"carrier","disruptionType":"carrier_outage","entityId":"hub-7","summary":"Hub 7 closed","occurredAt":"'"$(date -u +%Y-%m-%dT%H:%M:%SZ)"'","correlationKey":"hub-7"}' \
     | /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server "$BOOTSTRAP" \
         --producer.config /tmp/client.properties --topic commerce.operational-events
   ```

   A new case appears in the console and its **Timeline** shows the event.
6. **Traces.** Open the cloud's trace viewer and look for a trace that goes from `commerce-gateway`
   through `commerce-api` to `commerce-investigation-worker`.

### Tear down

All of this **deletes data** and stops the costs.

```bash
helm -n commerce uninstall commerce-platform
helm -n qdrant uninstall qdrant
kubectl delete namespace commerce qdrant keycloak   # waits for load balancers to be removed
# Empty what Terraform cannot delete while it holds data:
#   AWS:   aws s3 rm s3://<mlflow_bucket> --recursive  (and delete object versions, or set force_destroy = true)
#          ECR repositories: force_destroy = true, or delete the images
#   Azure: nothing extra unless deletion_protection added a resource-group lock (remove it)
#   GCP:   gcloud storage rm -r gs://<mlflow_bucket>/**  (or force_destroy = true)
cd deploy/terraform/<cloud>
terraform destroy
```

Check afterwards in the console that no load balancer, disk or IP address is left: those were
created by Kubernetes controllers, not by Terraform. Secrets Manager and Key Vault keep deleted
secrets for the recovery window (7 days by default); recreating the same environment in that
window needs them restored or purged.

---

## Kafka authentication by cloud

The API reads `KAFKA_BOOTSTRAP_SERVERS` and Spring Boot maps `SPRING_KAFKA_*` environment
variables onto `spring.kafka.*`; the values files set them through `apiJava.extraEnv`. The
investigation worker takes `config.kafka.securityProtocol` and `config.kafka.saslMechanism`, with
`AWS_MSK_IAM` and `GCP_IAM` for the cloud identities.

| | AWS: MSK Serverless | Azure: Event Hubs | Google Cloud: Managed Kafka |
|---|---|---|---|
| Bootstrap | `boot-....kafka-serverless.<region>.amazonaws.com:9098` | `<namespace>.servicebus.windows.net:9093` | `bootstrap.<cluster>.<region>.managedkafka.<project>.cloud.goog:9092` |
| Protocol | `SASL_SSL`, mechanism `AWS_MSK_IAM` | `SASL_SSL`, mechanism `PLAIN` | `SASL_SSL`, mechanism `OAUTHBEARER` (or `PLAIN`) |
| Credentials | Pod Identity role (`kafka-cluster:*` actions) | user `$ConnectionString`, password = connection string of the `commerce-app` rule (Key Vault `kafka-sasl-jaas-config`) | Workload Identity, role `managedkafka.client` |
| Library in the API (already included) | `software.amazon.msk:aws-msk-iam-auth` | none needed | `com.google.cloud.hosted.kafka:managed-kafka-auth-login-handler` |
| Topics | created by the API at its start | event hubs created by Terraform | topics created by Terraform |
| Environment variables | `SPRING_KAFKA_SECURITY_PROTOCOL=SASL_SSL`, `SPRING_KAFKA_PROPERTIES_SASL_MECHANISM=AWS_MSK_IAM`, `..._SASL_JAAS_CONFIG=software.amazon.msk.auth.iam.IAMLoginModule required;`, `..._SASL_CLIENT_CALLBACK_HANDLER_CLASS=software.amazon.msk.auth.iam.IAMClientCallbackHandler` | `SPRING_KAFKA_SECURITY_PROTOCOL=SASL_SSL`, `SPRING_KAFKA_PROPERTIES_SASL_MECHANISM=PLAIN`, `..._SASL_JAAS_CONFIG` from the Secret | `SPRING_KAFKA_SECURITY_PROTOCOL=SASL_SSL`, `SPRING_KAFKA_PROPERTIES_SASL_MECHANISM=OAUTHBEARER`, `..._SASL_LOGIN_CALLBACK_HANDLER_CLASS=com.google.cloud.hosted.kafka.auth.GcpLoginCallbackHandler`, `..._SASL_JAAS_CONFIG=org.apache.kafka.common.security.oauthbearer.OAuthBearerLoginModule required;` |

Event Hubs also supports Entra ID (OAUTHBEARER);
Terraform already gives the API's identity the *Azure Event Hubs Data Sender/Receiver* roles if
you move off the connection string later.

## Keycloak or a managed identity provider

| | Keycloak (operator, recommended here) | Amazon Cognito | Microsoft Entra ID | Google Identity Platform |
|---|---|---|---|---|
| Effort | Run and patch it yourself; one more database | Managed | Managed | Managed |
| Matches today's tokens | Yes: realm roles in `realm_access.roles`, `tenant_id` claim | Groups in `cognito:groups`; custom claims via a pre-token-generation Lambda | App roles in `roles`; custom claims via claims mapping or directory extensions | Custom claims set per user with the Admin SDK |
| Console sign-in library | `keycloak-js` (as built) | Needs a generic OIDC client | Needs MSAL or a generic OIDC client | Needs Firebase Auth / a generic OIDC client |
| Cost | Compute + database | Per monthly active user beyond the free tier | Included with Entra ID tenants (premium features cost extra) | Per monthly active user beyond the free tier |

Moving to a managed provider changes three things: `config.oidc.issuerUri` (and `jwkSetUri`,
which can then be left empty because the issuer is public), the API's role and tenant mapping in
`SecurityConfiguration.java` and the controllers (`realm_access.roles` and `tenant_id`), and the
console's sign-in code (`keycloak-js`). Keycloak avoids all three, which is why the guide uses it.

## Observability

All services send traces, metrics and logs with OTLP over HTTP to `config.otelExporterOtlpEndpoint`. Run an OpenTelemetry
Collector in the cluster (the `open-telemetry/opentelemetry-collector` Helm chart, or the cloud's
distribution) and change only its exporters per cloud:

| | Traces | Metrics | Dashboards |
|---|---|---|---|
| AWS | AWS X-Ray / CloudWatch Application Signals (ADOT collector, EKS add-on) | Amazon Managed Service for Prometheus (`prometheusremotewrite` with SigV4) | Amazon Managed Grafana |
| Azure | Application Insights (Azure Monitor exporter or the Azure Monitor OpenTelemetry distro) | Azure Monitor managed service for Prometheus (scrapes the collector's Prometheus endpoint) | Azure Managed Grafana |
| GCP | Cloud Trace (`googlecloud` exporter) | Google Cloud Managed Service for Prometheus (`googlemanagedprometheus` exporter; enabled in Terraform) | Cloud Monitoring dashboards or Grafana |

The collector needs its own workload identity with write access to the trace and metrics
services (add a role/identity like the ones in `identity.tf`). The Grafana dashboard in
[`infra/observability/grafana`](../infra/observability/grafana/) can be imported into any of the
managed Grafana services.

## Rough monthly cost drivers

**These are not quotes.** Prices differ by region, change over time, and depend on usage. Before
applying anything, model your configuration in the provider's calculator: the
[AWS Pricing Calculator](https://calculator.aws/), the
[Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/) or the
[Google Cloud Pricing Calculator](https://cloud.google.com/products/calculator).

What drives the bill, roughly from largest to smallest for this setup:

1. **GPU nodes** (only with `enable_gpu_pool = true` and a node running): billed per hour while the
   node exists, whether or not vLLM is busy. Keep the pool at 0 nodes when idle.
2. **Kafka.** MSK Serverless is billed per cluster-hour plus partitions and data, and is usually
   the largest non-GPU item on AWS; a small provisioned MSK cluster is cheaper for development.
   Event Hubs Standard is billed per throughput unit-hour; Managed Kafka per vCPU, memory and
   storage, with a 3-vCPU minimum.
3. **Kubernetes worker nodes:** the system/app pool (2 x 2-4 vCPU VMs by default) runs all the time.
4. **Kubernetes control plane:** EKS and GKE Standard charge a flat hourly fee per cluster
   (USD 0.10 per hour at the time of writing, about USD 73 per month). GKE's free-tier credit
   applies to zonal and Autopilot clusters, not to the regional cluster this module creates. AKS
   has a Free tier without SLA and a paid Standard tier billed per cluster-hour.
5. **PostgreSQL:** instance size, storage, backups; doubles with high availability.
6. **NAT gateways and load balancers:** hourly charges plus per-GB processing.
7. **Redis-compatible cache:** small serverless/shared-core tiers are modest; Azure Managed Redis
   bills per node-hour of the SKU (and doubles with high availability).
8. **Everything else** (secret store, registry storage, object storage, logs, metrics ingestion,
   traces): usually small at this scale, but log and metrics ingestion can grow quickly.
9. **LLM usage:** OpenAI or a managed model is billed per token, outside the cloud bill (or on it
   for Bedrock / Microsoft Foundry / Gemini Enterprise Agent Platform).

## Recommended managed services

Product names checked in December 2026; they change, so confirm in the provider's documentation.

| Component | AWS | Azure | Google Cloud | Notes |
|---|---|---|---|---|
| Kubernetes | Amazon EKS | Azure Kubernetes Service (AKS) | Google Kubernetes Engine (GKE) Standard | Standard (not Autopilot / AKS Automatic) keeps the GPU pool explicit |
| Container registry | Amazon ECR | Azure Container Registry | Artifact Registry | Immutable tags, vulnerability scanning |
| PostgreSQL | Amazon RDS for PostgreSQL (or Aurora PostgreSQL) | Azure Database for PostgreSQL flexible server | Cloud SQL for PostgreSQL (or AlloyDB) | Version 17; holds `commerce`, LangGraph checkpoints, `mlflow`, `keycloak` |
| Redis | Amazon ElastiCache for Valkey (serverless) | Azure Managed Redis | Memorystore for Valkey | AWS recommends Valkey for new ElastiCache workloads; Azure Cache for Redis is being retired in favour of Azure Managed Redis |
| Kafka / event streaming | Amazon MSK (Serverless or provisioned) | Azure Event Hubs (Kafka endpoint) | Google Cloud Managed Service for Apache Kafka | Auth differs per cloud, see above |
| Vector database | Qdrant Cloud (AWS Marketplace) or self-hosted Qdrant | Qdrant Cloud (Azure Marketplace) or self-hosted Qdrant | Qdrant Cloud (Google Cloud Marketplace) or self-hosted Qdrant | Native alternatives (OpenSearch, Azure AI Search, AlloyDB/Vector Search) would need a new retrieval adapter |
| Identity / OIDC | Keycloak on EKS, or Amazon Cognito | Keycloak on AKS, or Microsoft Entra ID | Keycloak on GKE, or Identity Platform | Managed IdPs need claim-mapping and console changes |
| Secrets | AWS Secrets Manager | Azure Key Vault | Secret Manager | Synced by External Secrets Operator |
| LLM: managed API | Amazon Bedrock | Azure OpenAI models in Microsoft Foundry (formerly Azure AI Foundry) | Gemini Enterprise Agent Platform (formerly Vertex AI) | Through the AI gateway |
| LLM: self-hosted | vLLM on EKS GPU nodes (g6 / L4) | vLLM on AKS GPU nodes (NC T4 / A10 / A100) | vLLM on GKE GPU nodes (G2 / L4) | This chart's `vllm` component |
| Embeddings | sentence-transformers in the agent pod; or Amazon Titan / Cohere on Bedrock | sentence-transformers in the pod; or Azure OpenAI embeddings | sentence-transformers in the pod; or Gemini embeddings | Changing the model changes the vector size; recreate the collection |
| ML tracking / registry | Amazon SageMaker AI with MLflow, or self-hosted MLflow | Azure Machine Learning (MLflow-compatible), or self-hosted MLflow | Gemini Enterprise Agent Platform Experiments and Model Registry, or self-hosted MLflow | The chart ships a self-hosted MLflow |
| Object storage | Amazon S3 | Azure Blob Storage | Cloud Storage | MLflow artifacts |
| Traces | AWS X-Ray / CloudWatch Application Signals | Application Insights (Azure Monitor) | Cloud Trace | Through an OpenTelemetry Collector |
| Metrics | Amazon Managed Service for Prometheus | Azure Monitor managed service for Prometheus | Google Cloud Managed Service for Prometheus | |
| Dashboards | Amazon Managed Grafana | Azure Managed Grafana | Cloud Monitoring (or Grafana) | |
| DNS | Amazon Route 53 | Azure DNS | Cloud DNS | ExternalDNS can manage records from Kubernetes |
| TLS certificates | AWS Certificate Manager | cert-manager + Let's Encrypt (or Key Vault certificates) | Google-managed certificates (Certificate Manager) | |
| Gateway API / load balancer | Application Load Balancer via AWS Load Balancer Controller | Application Gateway for Containers | GKE Gateway (external Application Load Balancer) | Ingress NGINX and Azure's add-on based on it get no more fixes |
| WAF | AWS WAF | Azure Web Application Firewall (on Application Gateway for Containers or Front Door) | Google Cloud Armor | |
| Frontend static hosting + CDN | Amazon S3 + Amazon CloudFront | Azure Static Web Apps, or Blob Storage + Azure Front Door | Cloud Storage + Cloud CDN, or Firebase Hosting | Optional: today the console is an nginx pod behind the gateway |
| CI/CD from GitHub Actions | GitHub OIDC provider + IAM role (`aws-actions/configure-aws-credentials`) | Entra ID workload identity federation (`azure/login`) | Workload Identity Federation (`google-github-actions/auth`) | No long-lived cloud keys in GitHub secrets |

## Which cloud to pick

All three run this platform with the same chart and the same application code; the differences
are in the managed services around it. **Azure** is the natural choice if the organisation
already uses Entra ID and wants Azure OpenAI models in Microsoft Foundry, and its Event Hubs Kafka
endpoint works with the API unchanged, but Application Gateway for Containers and Managed Redis
add setup steps. **Google Cloud** has the most hands-off Kubernetes for GPUs (GKE installs the
driver and device plugin) and a managed Kafka that is real Apache Kafka, at the cost of an extra
client library for its authentication. **AWS** has the widest choice of instance types and
managed services and the largest operator community, but needs the most add-ons (load balancer
controller, device plugin) and its MSK Serverless requires both a library change and a
comparatively high fixed price for a small environment. If none of that decides it, pick the
cloud whose account, credits and support contract you already have: the code does not favour
one.
