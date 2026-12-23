<!-- Author: Animesh Kumar Dubey -->
# Kubernetes deployment

The Helm chart in `helm/online-exam` runs the four services of the platform: the API gateway, the web app, the exam service and the AI risk service. MongoDB and Kafka are not part of it. Use managed ones or your own operators.

## What you need

- Kubernetes 1.27 or newer, with a network plugin that enforces network policies and with metrics-server for the autoscalers.
- MongoDB as a replica set, because the exam service uses transactions.
- Kafka with the topics from `infra/kafka-topics.sh`. That script also shows the logins and the rights of the two services. Set `kafka.securityProtocol=SASL_SSL` for a broker with TLS and SCRAM-SHA-512 passwords.
- The Kubernetes Gateway API and a controller for it, such as Envoy Gateway. Set `publicRoute.gatewayClassName`, or use a Gateway that is there already.
- An OpenID Connect sign-in service. Its tokens need the audience `exam-api` and the claims `tenant_id` and `role`. The browser client uses PKCE and has no secret.
- The four images in a registry that the cluster can read. CI builds them and doesn't publish them, so push your own.

## Install

Create the secret first, best with External Secrets or your cloud's secret manager. Never commit it.

| Key | Example |
|---|---|
| `mongodb-uri` | `mongodb+srv://user:password@cluster.example.net/exam_platform` |
| `kafka-bootstrap-servers` | `broker-1:9092,broker-2:9092` |
| `kafka-exam-password`, `kafka-ai-password` | Only with `kafka.securityProtocol` |

```bash
helm upgrade --install online-exam deploy/helm/online-exam \
  --namespace online-exam --create-namespace \
  --set publicRoute.host=exam.example.com \
  --set publicRoute.tlsSecretName=exam-tls \
  --set oidc.authority=https://login.example.com/realms/exam
helm test online-exam --namespace online-exam --logs
```

`helm test` checks through the gateway that the web app asks for a sign-in and that a call without a token is answered with 401.

Images come from `images.gateway`, `images.exam`, `images.ai` and `images.web`, each with a `repository` and a `tag`. Without a tag, the chart's `appVersion` is used. The comments in `values.yaml` explain the other settings.

## What the chart sets up

- **Pods:** no root user, a read-only file system, no Linux capabilities and no access to the Kubernetes API. Only `/tmp` and the generated nginx configuration can be written.
- **Probes:** the AI service is ready only while its Kafka worker runs. A Kafka outage makes it not ready, but doesn't restart it. The exam service is ready only while MongoDB answers.
- **Updates:** a stopping gateway, web or exam pod waits 5 seconds, so that no new requests arrive, and then finishes the open ones.
- **Scaling:** one autoscaler per service, by processor use. The AI service stops at 3 copies, because its topic has 3 partitions.
- **Node maintenance:** at most one pod of a service is moved at a time. This also works when only one copy runs, but then the service is away for a moment.
- **Network:** only the gateway can be called from outside. It reaches the web app and the exam service. The web app reaches nothing. The exam service takes calls from the gateway and from the monitoring namespace, the AI service from the exam service and the monitoring namespace. Outgoing traffic is limited to DNS, the ports of MongoDB and Kafka, and HTTPS for the sign-in service. The gateway may use HTTPS for the sign-in service too, and all but the web app port 4318 for traces and logs. Set `networkPolicy.publicFrom` to your Gateway API controller, and add address ranges to `networkPolicy.dataEgress`. Another port, for example Qdrant's 6333, has to be added there too.
- **Metrics:** pods carry the usual `prometheus.io/*` annotations. The alert rules in `monitoring/alerts.yml` also work in a cluster when Prometheus scrapes by these annotations and calls the jobs `gateway`, `exam-service` and `ai-risk`, with one gap: a service without any pod isn't scraped, so `ServiceDown` can't see it. Add an alert on `kube_deployment_status_replicas_available` for that.

## Try it in a small cluster

`kind/ci-install.sh` installs MongoDB, Redpanda and the chart in the current cluster. Then it calls the public address, checks the sign-in settings, sends a measurement through Kafka and the model, and tries to get around the network policies. CI runs it in kind.

```bash
kind create cluster
docker build -t online-exam-gateway:ci services/gateway
docker build -t online-exam-service:ci services/exam-service
docker build -t online-exam-ai-risk:ci .
docker build -t online-exam-web:ci frontend
kind load docker-image online-exam-{gateway,service,ai-risk,web}:ci
deploy/kind/ci-install.sh
```

## Before real exams

The replica counts, limits and autoscaler values are starting points. Run `infra/load/run_load.py` against a copy of your own environment and set them from the results. The chart doesn't cover backups and restore tests for MongoDB, image signing, or the services that collect logs and traces.
