<!-- Author: Animesh Kumar Dubey -->

# Development, Testing, and Deployment Roadmap

> Everything in this design is built and tested. The cloud setup for AWS, Azure and GCP is written and checked in CI but has never been applied to a real cloud account; see the [cloud deployment guide](07-cloud-deployment.md). See [What is built](../README.md#what-is-built) and [Planned work](../README.md#planned-work) in the README.

## Build sequence

### Phase 0 — Product and architecture baseline

- Finalize the synthetic disruption scenario, event contracts, trust boundaries, and success metrics.
- Create architecture and threat-model diagrams; identify what data each component can access.
- Define OpenAPI schemas, topic contracts, and tenant/role model.

### Phase 1 — Local platform foundation

- Create Java API, Python agent service, React console, PostgreSQL, Redis, Kafka, Qdrant, and Keycloak profiles.
- Add Docker Compose, environment templates, health/readiness probes, and seed synthetic data.
- Establish CI lint, unit, integration, frontend, container-build, and coverage jobs.

### Phase 2 — AI vertical slice

- Implement baseline stockout/delay risk scoring and a documented synthetic training/evaluation dataset.
- Build Qdrant ingestion and tenant-filtered retrieval for policy/playbook documents.
- Implement supervisor plus inventory, fulfillment, and customer-impact agents in a checkpointed graph.
- Require structured outputs, citations, bounded tools, timeouts, retries, and token/cost budgets.
- Build the recommendation packet and deterministic policy gate; no real action integrations.

### Phase 3 — Human approval and simulation

- Implement deterministic sandbox scenarios and before/after metrics.
- Add maker-checker approval, rejection, expiry, and audit recording.
- Add UI views for investigation trace, evidence, confidence, and simulation comparison.

### Phase 4 — Quality and hardening

- Add unit, API, contract, integration, graph evaluation, security, and end-to-end tests.
- Measure backend coverage from generated reports and enforce a 90% threshold where feasible.
- Test prompt injection, cross-tenant retrieval, duplicate/out-of-order events, dependency failure, checkpoint resume, model timeout, and cost ceilings.
- Add load tests, dashboards, alerts, image scanning, SBOM, signing, and rollback procedures.

### Phase 5 — Kubernetes and cloud deployments

- Deploy first to a local Kubernetes cluster using Helm and non-production synthetic data.
- Validate autoscaling, resource requests/limits, network policies, workload identity, secrets, and database migrations.
- Cloud overlays for EKS, GKE, and AKS are built: Terraform per cloud in `deploy/terraform/` and Helm values per cloud, checked in CI with `terraform validate` and kubeconform. Applying them to a real account is the remaining step; follow the [cloud deployment guide](07-cloud-deployment.md).
- Run a controlled demo and document recovery, backup/restore, and teardown procedures.

## Local development commands (target interface)

```bash
cp .env.example .env
docker compose up --build
```

```bash
cd frontend
npm install
npm run dev
```

The local LLM and embedding provider must be explicitly configured. Tests use deterministic fake model and embedding adapters; they do not require external model credentials.

## Test strategy

- Python: unit tests for schemas, risk features, prompt contracts, RAG filters, graph routing, retries, and output validation.
- Java: unit/API/authorization tests for tenant isolation, idempotency, policies, maker-checker, and audit immutability.
- Integration: PostgreSQL, Redis, Kafka, and Qdrant through ephemeral test services; provider calls mocked at the adapter boundary.
- AI evaluation: fixed labeled cases for risk quality, retrieval relevance, citation validity, unsupported claims, and agent stopping behavior.
- Frontend: component and workflow tests for evidence display, approval gates, stale-data warnings, and accessible error states.
- End-to-end: synthetic event → case → analysis → simulation → approval decision → audit record.

## Deployment controls

- Keep all secrets in a cloud secret manager and use short-lived workload identities.
- Do not expose Qdrant, Kafka, PostgreSQL, Redis, or the Python agent service publicly.
- Apply per-tenant quotas, request limits, allowlisted tools, and network egress policy.
- Use signed/versioned images, pinned dependencies, migration checks, readiness probes, and progressive rollout.
- Monitor model quality and data drift; disable recommendations when evidence freshness, retrieval, or model health violates policy.
- Keep production execution disabled until a separately reviewed action adapter, authorization model, and rollback path exist.
