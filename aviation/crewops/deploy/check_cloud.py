#!/usr/bin/env python3
"""Checks the chart's cloud values against the Terraform of the same cloud, without a cloud: every secret the pods read
is one Terraform makes, Kafka and Redis are called the way that cloud wants it, the load balancer finds a certificate
and the health path of the pods, autoscaling has a metrics-server, the cloud still offers the Kubernetes version, and
two limits `terraform validate` cannot see (overlapping subnets and the number of event hubs on Azure).

    helm template crewops deploy/helm/crewops -f deploy/helm/crewops/values-aws.yaml > /tmp/r/values-aws.yaml
    (and the same for azure and gcp)
    python3 deploy/check_cloud.py /tmp/r
"""

# Author: Animesh Kumar Dubey
import ipaddress
import itertools
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CLOUDS = ("aws", "azure", "gcp")
REDIS_PORT = {"aws": "6379", "azure": "10000", "gcp": "6378"}
# Event hubs in one namespace (learn.microsoft.com/azure/event-hubs/event-hubs-quotas, read 2026-12-27).
EVENT_HUBS = {"Basic": 10, "Standard": 10, "Premium": 100}
# The earlier end of normal support on Amazon EKS and Azure Kubernetes Service, from their release calendars
# (docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html and
# learn.microsoft.com/azure/aks/supported-kubernetes-versions, read 2026-12-27). Azure makes no new cluster after it.
KUBERNETES_ENDS = {"1.35": date(2027, 3, 27), "1.36": date(2027, 6, 30), "1.37": date(2027, 10, 31)}
WARN_BEFORE = timedelta(days=60)
KAFKA_CLIENTS = {"crew-ops-api", "roster-service", "notification-service"}


def terraform(cloud: str) -> str:
    return "\n".join(p.read_text() for p in sorted((HERE / "terraform" / cloud).glob("*.tf")))


def default(text: str, variable: str) -> str:
    return re.search(rf'variable "{variable}" {{.*?default\s+= "([^"]*)"', text, re.S).group(1)


def terraform_secrets(cloud: str, text: str) -> set[str]:
    keys = re.findall(r'"([a-z-]+)"', re.search(r"\n  secrets = \[(.*?)\]", text, re.S).group(1))
    name, env = default(text, "name"), default(text, "environment")
    form = {"aws": f"{name}/{env}/{{}}", "azure": "{}", "gcp": f"{name}-{env}-{{}}"}[cloud]
    return {form.format(k) for k in keys}


def walk(node, key):
    """Every value stored under `key` anywhere in a document."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from walk(v, key)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item, key)


def way_in(cloud: str, docs: list[dict]) -> list[str]:
    """The certificate of the HTTPS listener, and the health check of every Service that has a public route."""
    wrong = []
    for gateway in (d for d in docs if d["kind"] == "Gateway"):
        notes = gateway["metadata"].get("annotations", {})
        for listener in (x for x in gateway["spec"]["listeners"] if x["protocol"] == "HTTPS"):
            tls = listener.get("tls")
            if tls is not None and not (tls.get("certificateRefs") or tls.get("options")):
                wrong.append("the Gateway's tls block has no certificateRefs and no options; the API server refuses it")
            secret = bool(tls and tls.get("certificateRefs"))
            has = {
                "aws": gateway["spec"].get("infrastructure", {}).get("parametersRef", {}).get("kind")
                == "LoadBalancerConfiguration",
                "azure": secret and "cert-manager.io/cluster-issuer" in notes,
                "gcp": not secret and "networking.gke.io/certmap" in notes,
            }
            if not has[cloud]:
                wrong.append("nothing gives the HTTPS listener its certificate")
    ready = {}
    for doc in (d for d in docs if d["kind"] == "Deployment"):
        for probe in walk(doc, "readinessProbe"):
            ready[doc["metadata"]["name"]] = probe["httpGet"]["path"]
    asked = {}
    for doc in docs:
        if doc["kind"] == "HealthCheckPolicy":
            asked[doc["spec"]["targetRef"]["name"]] = next(walk(doc, "requestPath"))
        elif doc["kind"] == "TargetGroupConfiguration":
            name, rule = doc["spec"]["targetReference"]["name"], doc["spec"]["defaultConfiguration"]
            asked[name] = rule["healthCheckConfig"]["healthCheckPath"]
            if rule["targetType"] != "ip":
                wrong.append(f"{name}: a ClusterIP Service takes only target type ip")
    routes = (d for d in docs if d["kind"] == "HTTPRoute")
    for name in sorted({ref["name"] for route in routes for refs in walk(route, "backendRefs") for ref in refs}):
        # Without a policy Azure takes the pods' readiness probe; the others ask for /, where the gateway answers 401.
        path = asked.get(name, ready[name] if cloud == "azure" else "/")
        if path != ready[name]:
            wrong.append(f"the load balancer asks {name} for {path}, not for {ready[name]}")
    return wrong


def kubernetes(text: str, today: date) -> tuple[list[str], list[str]]:
    """What is wrong with the Kubernetes version, and what is only worth a warning: a date that passes must not stop
    the build. Google picks the version from its release channel."""
    if 'variable "kubernetes_version"' not in text:
        return [], []
    version = default(text, "kubernetes_version")
    if version not in KUBERNETES_ENDS:
        return [f"Kubernetes {version} is not in KUBERNETES_ENDS of check_cloud.py, the versions with support"], []
    if today + WARN_BEFORE < KUBERNETES_ENDS[version]:
        return [], []
    return [], [
        f"normal support of Kubernetes {version} ends on {KUBERNETES_ENDS[version]}: raise kubernetes_version in "
        "deploy/terraform and KUBERNETES_ENDS in deploy/check_cloud.py"
    ]


def check(cloud: str, docs: list[dict]) -> list[str]:
    text, wrong = terraform(cloud), []
    asked, filled = set(), set()
    for doc in docs:
        if doc["kind"] == "ExternalSecret":
            asked |= {d["remoteRef"]["key"] for d in doc["spec"]["data"]}
            filled |= {d["secretKey"] for d in doc["spec"]["data"]}
        elif doc["kind"] == "SecretProviderClass":
            data = doc["spec"]["secretObjects"][0]["data"]
            asked |= {d["objectName"] for d in data}
            filled |= {d["key"] for d in data}
    made = terraform_secrets(cloud, text)
    if asked != made:
        wrong.append(f"secrets only in the chart {sorted(asked - made)}, only in Terraform {sorted(made - asked)}")
    read = {r["key"] for doc in docs for r in walk(doc, "secretKeyRef") if r["name"] == "crewops-runtime"}
    if read - filled:
        wrong.append(f"pods read secret keys that nothing fills: {sorted(read - filled)}")

    config = next(d["data"] for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "crewops-config")
    for name in ("KAFKA_SECURITY_PROTOCOL", "SPRING_KAFKA_SECURITY_PROTOCOL"):
        if config.get(name) != "SASL_SSL":
            wrong.append(f"{name} is {config.get(name)}; the managed Kafka takes only SASL_SSL")
    if config["REDIS_PORT"] != REDIS_PORT[cloud]:
        wrong.append(f"redisPort {config['REDIS_PORT']} is not {REDIS_PORT[cloud]}")
    for doc in docs:
        if doc["kind"] != "Deployment" or doc["metadata"]["name"].removeprefix("crewops-") not in KAFKA_CLIENTS:
            continue
        env = {e["name"] for c in doc["spec"]["template"]["spec"]["containers"] for e in c["env"]} | set(config)
        lacks = {"SPRING_KAFKA_PROPERTIES_SASL_JAAS_CONFIG", "SPRING_DATA_REDIS_URL"} - env
        if lacks:
            wrong.append(f"{doc['metadata']['name']} has no {sorted(lacks)}")
    if not any(d["kind"] == "Job" and d["metadata"]["name"] == "crewops-setup" for d in docs):
        wrong.append("no Job makes the network tables")
    wrong += way_in(cloud, docs)
    if cloud == "aws":  # the other two clusters come with a metrics-server
        if any(d["kind"] == "HorizontalPodAutoscaler" for d in docs) and not re.search(r"metrics-server\s+= {", text):
            wrong.append("autoscaling on CPU needs the metrics-server add-on")
        elif not re.search(r"from_port\s+= 10251\n", text):
            wrong.append("the API server cannot reach the metrics-server add-on, which listens on port 10251")
        if re.search(r"manage_master_user_password\s+= true", text):
            wrong.append("RDS would change the database password every seven days, and nothing copies it to the pods")
    if cloud == "azure":
        nets = [ipaddress.ip_network(n) for n in re.findall(r'address_prefixes\s+= \["([\d./]+)"\]', text)]
        wrong += [f"subnets {a} and {b} overlap" for a, b in itertools.combinations(nets, 2) if a.overlaps(b)]
        sku = re.search(r'"azurerm_eventhub_namespace" "main" {.*?sku\s+= "(\w+)"', text, re.S).group(1)
        topics = re.search(r'variable "topics" {.*?default = \[(.*?)\]', text, re.S).group(1)
        hubs = 2 * len(re.findall(r'"[\w.]+"', topics))
        if hubs > EVENT_HUBS[sku]:
            wrong.append(f"{hubs} event hubs, but {sku} allows {EVENT_HUBS[sku]} in a namespace")
    return wrong


def main(folder: str) -> int:
    failed, today = 0, datetime.now(UTC).date()
    for cloud in CLOUDS:
        docs = [d for d in yaml.safe_load_all((Path(folder) / f"values-{cloud}.yaml").read_text()) if d]
        wrong, soon = kubernetes(terraform(cloud), today)
        for line in soon:
            print(f"::warning::{cloud}: {line}")
        for line in check(cloud, docs) + wrong:
            failed += 1
            print(f"{cloud}: {line}")
    print("the cloud values fit their Terraform" if not failed else f"{failed} problems")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
