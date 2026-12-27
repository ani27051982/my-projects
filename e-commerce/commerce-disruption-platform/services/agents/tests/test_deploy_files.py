# Author: Animesh Kumar Dubey
"""The chart, the alert rules and Terraform against what the code really accepts and sends."""

import ipaddress
import re
from pathlib import Path

import pytest
import yaml

from app.providers import EMBEDDING_PROVIDERS, LLM_PROVIDERS
from app.rerank import RERANKERS
from app.triage import TRIAGE_PROVIDERS

ROOT = Path(__file__).parents[3]
CHART = ROOT / "deploy/helm/commerce-platform"
TERRAFORM = ROOT / "deploy/terraform"


def values(name="values.yaml"):
    return yaml.safe_load((CHART / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("file", sorted(path.name for path in CHART.glob("values*.yaml")))
def test_the_chart_names_only_models_the_code_knows(file):
    ai = values(file)["ai"]
    chosen = {
        "reranker": (ai.get("reranker", "none"), RERANKERS),
        "triageProvider": (ai.get("triageProvider", "keyword"), TRIAGE_PROVIDERS),
        "embedding": (ai.get("embedding", {}).get("provider", "openai"), EMBEDDING_PROVIDERS),
        "llm": (ai.get("llm", {}).get("provider", "openai"), LLM_PROVIDERS),
    }
    assert {name for name, (value, known) in chosen.items() if value not in known} == set()


def subnets(cloud, network, sizes):
    """The parts of the network that Terraform gives to the load balancer by default."""
    text = (TERRAFORM / cloud / "variables.tf").read_text(encoding="utf-8")
    cidr = re.search(rf'variable "{network}".*?default\s*=\s*"([^"]+)"', text, re.S).group(1)
    parts = list(ipaddress.ip_network(cidr).subnets(new_prefix=24))
    return {str(parts[number]) for number in sizes}


def test_the_public_load_balancer_of_each_cloud_may_reach_the_gateway():
    def allowed(cloud):
        rules = values(f"values-{cloud}.yaml")["networkPolicy"]["ingressFrom"]
        return {rule["ipBlock"]["cidr"] for rule in rules}

    zones = re.search(
        r'variable "az_count".*?default\s*=\s*(\d+)',
        (TERRAFORM / "aws/variables.tf").read_text(encoding="utf-8"),
        re.S,
    )
    public = range(48, 48 + int(zones.group(1)))
    assert allowed("aws") == subnets("aws", "vpc_cidr", public)
    assert allowed("azure") == subnets("azure", "vnet_cidr", [18])
    assert allowed("gcp") == {"130.211.0.0/22", "35.191.0.0/16"}


def test_eks_enforces_the_network_policies():
    text = (TERRAFORM / "aws/eks.tf").read_text(encoding="utf-8")
    assert re.search(r'enableNetworkPolicy\s*=\s*"true"', text)


def test_msk_lets_our_producers_write_without_doubles():
    text = (TERRAFORM / "aws/identity.tf").read_text(encoding="utf-8")
    cluster = re.search(r'sid\s*=\s*"MskCluster".*?resources', text, re.S).group(0)
    assert "kafka-cluster:WriteDataIdempotently" in cluster


def test_an_alert_that_holds_back_others_names_rules_that_exist():
    groups = yaml.safe_load((CHART / "files/alerts.yml").read_text(encoding="utf-8"))["groups"]
    rules = {rule["alert"] for group in groups for rule in group["rules"]}
    settings = yaml.safe_load(
        (ROOT / "infra/observability/alertmanager.yml").read_text(encoding="utf-8")
    )
    matchers = [
        matcher
        for rule in settings["inhibit_rules"]
        for matcher in rule["source_matchers"] + rule["target_matchers"]
    ]
    names = {
        name
        for matcher in matchers
        if matcher.startswith("alertname")
        for name in matcher.split('"')[1].split("|")
    }
    assert names and names <= rules
    # Most rules add up all services, so their alerts have no job that two of them could share.
    assert all("equal" not in rule for rule in settings["inhibit_rules"])
