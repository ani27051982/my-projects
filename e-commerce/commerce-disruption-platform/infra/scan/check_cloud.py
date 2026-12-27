# Author: Animesh Kumar Dubey
"""Fails when the Terraform or the cloud guide lacks something that a first cloud install needs.

Neither `terraform validate` nor the schemas see it. What the chart itself needs is in
deploy/helm/check_chart.sh. Run it from the project folder:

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
CHART = Path("deploy/helm/commerce-platform")
GUIDE = Path("docs/07-cloud-deployment.md")


def terraform(cloud: str) -> str:
    folder = Path("deploy/terraform") / cloud
    return "\n".join(file.read_text() for file in sorted(folder.glob("*.tf")))


def default_of(text: str, variable: str) -> str:
    block = text.split(f'variable "{variable}"', 1)[1]
    return re.search(r'default\s*=\s*"([^"]+)"', block).group(1)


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


def problems() -> list[str]:
    found = []
    # The other two clusters come with it.
    values = (CHART / "values-aws.yaml").read_text()
    scales = re.search(r"autoscaling:\s*\{?\s*enabled: true", values)
    if scales and not re.search(r"^\s*metrics-server\s*=", terraform("aws"), re.M):
        found.append("aws: autoscaling reads CPU use from metrics-server, which is missing")
    # These load balancers ask for / and want 200. Our gateway answers there with the console, but
    # Keycloak with a redirect, so the guide has to name another path for it.
    guide = GUIDE.read_text()
    for cloud, start, field in (
        ("aws", "## AWS (EKS)", "healthCheckPath"),
        ("gcp", "## Google Cloud (GKE)", "requestPath"),
    ):
        if f"{field}: /realms/master" not in guide.split(f"\n{start}\n", 1)[1].split("\n## ", 1)[0]:
            found.append(f"{cloud}: the guide gives the load balancer no health path for Keycloak")
    # Definitions from the main branch may be newer than the controller that is installed.
    if "aws-load-balancer-controller/refs/heads/" in guide:
        found.append("aws: the controller's definitions come from a branch, not a release")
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
    print("\n".join(result) or "Autoscaling, health paths and versions in the guide are in order.")
    raise SystemExit(1 if result else 0)
