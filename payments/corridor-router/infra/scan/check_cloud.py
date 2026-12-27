# Author: Animesh Kumar Dubey
"""Fails when the Terraform and the cloud values files no longer fit the clouds or the code.

Terraform validates neither a topic that nobody creates, nor a pod that is bigger than its machine,
nor a service that the cloud no longer sells. Run it from the project folder:

    python3 infra/scan/check_cloud.py
    python3 infra/scan/check_cloud.py versions [--weekly]

The second form looks at the Kubernetes versions. Their support ends on a date, and a date alone
must not stop anybody's build: it only warns. With --weekly it fails for a version that a new
cluster can no longer have.
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

# The end of normal support and the last day for a new cluster, from the release calendars
# (docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html and
# learn.microsoft.com/azure/aks/supported-kubernetes-versions), read on 27 December 2026. Amazon
# still makes clusters during its extended support, at a higher price; Azure does not.
KUBERNETES_ENDS = {
    "aws": {
        "1.35": (date(2027, 3, 27), date(2028, 3, 27)),
        "1.36": (date(2027, 8, 2), date(2028, 8, 2)),
        "1.37": (date(2027, 12, 1), date(2028, 12, 1)),
    },
    "azure": {
        "1.35": (date(2027, 3, 31), date(2027, 3, 31)),
        "1.36": (date(2027, 6, 30), date(2027, 6, 30)),
        "1.37": (date(2027, 10, 31), date(2027, 10, 31)),
    },
}
WARN_BEFORE = timedelta(days=90)
# CPUs and memory in GiB, as the clouds publish them.
MACHINES = {
    "m6i.large": (2, 8),
    "m6i.xlarge": (4, 16),
    "Standard_D4s_v5": (4, 16),
    "e2-standard-4": (4, 16),
    "g5.xlarge": (4, 16),
    "Standard_NC4as_T4_v3": (4, 28),
    "g2-standard-8": (8, 32),
}
FREE_FOR_PODS = 0.9  # Kubernetes and the system keep the rest
CODE = [
    "services/route-policy/app/worker.py",
    "services/route-policy/app/analytics.py",
    "services/route-policy/app/fx_worker.py",
    "services/payout-api-java/src/main/java/com/animesh/payments/outbox/OutboxWriter.java",
]
TOPIC = r"corridor\.(?:[a-z]+-[a-z]+|analytics)(?:\.dlq)?"
CHART = Path("deploy/helm/corridor-router")


def default_of(text: str, variable: str) -> str:
    block = text.split(f'variable "{variable}"', 1)[1]
    return re.search(r'default\s*=\s*\[?"([^"]+)"', block).group(1)


def number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def versions(cloud: str, variables: str, today: date) -> tuple[list[str], list[str]]:
    """What is worth a warning, and what no new cluster can have any more."""
    if 'variable "kubernetes_version"' not in variables:
        return [], []  # Google picks the version from its release channel
    version, ends = default_of(variables, "kubernetes_version"), KUBERNETES_ENDS[cloud]
    todo = (
        f"Raise kubernetes_version in deploy/terraform/{cloud}/variables.tf, and add the version "
        "to KUBERNETES_ENDS in infra/scan/check_cloud.py if it is missing there."
    )
    name = f"{cloud}: Kubernetes {version}"
    if version not in ends:
        if number(version) < min(number(known) for known in ends):
            return [], [f"{name} is older than every version in KUBERNETES_ENDS. {todo}"]
        return [f"{name} is not in KUBERNETES_ENDS of infra/scan/check_cloud.py."], []
    support, new_clusters = ends[version]
    if new_clusters < today:
        return [], [f"{name} is no longer offered for new clusters since {new_clusters}. {todo}"]
    if support - WARN_BEFORE < today:
        return [f"normal support of Kubernetes {version} ends on {support} ({cloud}). {todo}"], []
    return [], []


def topics(cloud: str, main: str) -> list[str]:
    if "auto.create.topics.enable=true" in main:
        return []
    used = {name for file in CODE for name in re.findall(TOPIC, Path(file).read_text())}
    return [
        f"{cloud}: nobody creates the topic {name}"
        for name in sorted(used)
        if f'"{name}"' not in main
    ]


def sizes(cloud: str, main: str, variables: str, core: str) -> list[str]:
    defaults = (CHART / "values.yaml").read_text()
    own = (CHART / f"values-{cloud}.yaml").read_text()
    found = []
    cpus = max(int(n) for n in re.findall(r'requests: \{cpu: "?(\d+)"?,', defaults + own))
    machine = default_of(variables, core)
    if cpus > MACHINES[machine][0] * FREE_FOR_PODS:
        found.append(f"{cloud}: a pod that asks for {cpus} CPUs does not fit on {machine}")
    gpu = next(m for m in MACHINES if f'"{m}"' in main)
    limit = r"nvidia\.com/gpu: 1, memory: (\d+)Gi"
    memory = int((re.search(limit, own) or re.search(limit, defaults)).group(1))
    if memory > MACHINES[gpu][1] * FREE_FOR_PODS:
        found.append(f"{cloud}: vLLM with {memory} GiB does not fit on {gpu}")
    return found


def services(cloud: str, main: str) -> list[str]:
    found = []
    if cloud == "azure" and '"azurerm_redis_cache"' in main:
        found.append("azure: new customers cannot create an Azure Cache for Redis any more")
    # The other two clusters come with it.
    scales = "autoscaling: {enabled: true" in (CHART / f"values-{cloud}.yaml").read_text()
    if cloud == "aws" and scales and not re.search(r"^\s*metrics-server\s*=", main, re.M):
        found.append("aws: autoscaling reads CPU use from metrics-server, which is missing")
    return found


def problems() -> list[str]:
    found = []
    core = {"aws": "core_instance_types", "azure": "core_vm_size", "gcp": "core_machine_type"}
    for cloud, variable in core.items():
        folder = Path("deploy/terraform") / cloud
        main, variables = (folder / "main.tf").read_text(), (folder / "variables.tf").read_text()
        found += topics(cloud, main) + services(cloud, main)
        found += sizes(cloud, main, variables, variable)
    return found


def check_versions(today: date, weekly: bool) -> int:
    failed = 0
    for cloud in ("aws", "azure", "gcp"):
        variables = (Path("deploy/terraform") / cloud / "variables.tf").read_text()
        soon, gone = versions(cloud, variables, today)
        for line in soon + gone:
            print(f"::{'error' if weekly and line in gone else 'warning'}::{line}")
        failed += len(gone)
    print("The Kubernetes versions were compared with the release calendars.")
    return 1 if weekly and failed else 0


if __name__ == "__main__":
    if "versions" in sys.argv[1:]:
        raise SystemExit(check_versions(datetime.now(UTC).date(), "--weekly" in sys.argv[1:]))
    result = problems()
    print("\n".join(result) or "Services, topics and machine sizes are in order.")
    raise SystemExit(1 if result else 0)
