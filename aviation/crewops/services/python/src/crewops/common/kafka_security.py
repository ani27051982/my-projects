"""How the Kafka clients sign in: librdkafka settings from the environment.

    KAFKA_SECURITY_PROTOCOL  PLAINTEXT (default, as in Docker Compose), SSL or SASL_SSL
    KAFKA_SASL_MECHANISM     PLAIN or SCRAM-SHA-256 / -512 with KAFKA_SASL_USERNAME and KAFKA_SASL_PASSWORD, or
                             AWS_MSK_IAM: short-lived tokens signed with the pod's AWS role for the region in
                             AWS_REGION (needs the `cloud` extra)

The Java services take the same choice through Spring's own names; the Helm chart sets both from config.kafka."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

MSK_IAM = "AWS_MSK_IAM"


def msk_token(region: str) -> Callable[[str], tuple[str, float]]:
    """librdkafka's token callback: (token, expiry in seconds since 1970)."""

    def token(_config: str) -> tuple[str, float]:
        from aws_msk_iam_sasl_signer import MSKAuthTokenProvider

        value, expiry_ms = MSKAuthTokenProvider.generate_auth_token(region)
        return value, expiry_ms / 1000

    return token


def client_config(env: dict[str, str] | None = None) -> dict[str, Any]:
    """The settings to add to every Producer, Consumer and AdminClient; {} for a plain-text broker."""
    env = dict(os.environ) if env is None else env
    protocol = env.get("KAFKA_SECURITY_PROTOCOL", "") or "PLAINTEXT"
    if protocol == "PLAINTEXT":
        return {}
    out: dict[str, Any] = {"security.protocol": protocol}
    if not protocol.startswith("SASL_"):
        return out
    mechanism = env.get("KAFKA_SASL_MECHANISM", "")
    if mechanism == MSK_IAM:
        region = env.get("AWS_REGION", "")
        if not region:
            raise ValueError("KAFKA_SASL_MECHANISM=AWS_MSK_IAM needs AWS_REGION")
        return {**out, "sasl.mechanism": "OAUTHBEARER", "oauth_cb": msk_token(region)}
    user, password = env.get("KAFKA_SASL_USERNAME", ""), env.get("KAFKA_SASL_PASSWORD", "")
    if not (mechanism and user and password):
        raise ValueError(f"{protocol} needs KAFKA_SASL_MECHANISM, KAFKA_SASL_USERNAME and KAFKA_SASL_PASSWORD")
    return {**out, "sasl.mechanism": mechanism, "sasl.username": user, "sasl.password": password}
