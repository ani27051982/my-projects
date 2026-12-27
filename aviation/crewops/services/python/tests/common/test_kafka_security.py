# Author: Animesh Kumar Dubey
"""SASL and TLS settings reach every Kafka client, and the topics step makes what the services need."""

import json
import sys
import types

import confluent_kafka
import confluent_kafka.admin
import pytest
from typer.testing import CliRunner

from crewops import cli
from crewops.common import contracts
from crewops.common.bus import KafkaBus, consume_forever
from crewops.common.kafka_security import client_config

EVENT_HUBS = {
    "KAFKA_SECURITY_PROTOCOL": "SASL_SSL",
    "KAFKA_SASL_MECHANISM": "PLAIN",
    "KAFKA_SASL_USERNAME": "$ConnectionString",
    "KAFKA_SASL_PASSWORD": "Endpoint=sb://example/;SharedAccessKey=abc=",
}


def test_sasl_settings_reach_the_producer_and_the_consumer(monkeypatch):
    seen = {}

    class Consumer:
        def __init__(self, config):
            seen["consumer"] = config

        def subscribe(self, topics): ...
        def close(self): ...

    monkeypatch.setattr(confluent_kafka, "Producer", lambda config: seen.update(producer=config))
    monkeypatch.setattr(confluent_kafka, "Consumer", Consumer)
    for name, value in EVENT_HUBS.items():
        monkeypatch.setenv(name, value)
    KafkaBus("evh:9093")
    consume_forever("evh:9093", "g", ["notam.raw.v1"], print, stop=lambda: True)
    for config in seen.values():
        assert config["security.protocol"] == "SASL_SSL" and config["sasl.mechanism"] == "PLAIN"
        assert config["sasl.username"] == "$ConnectionString"
        assert config["sasl.password"] == EVENT_HUBS["KAFKA_SASL_PASSWORD"]


def test_plain_text_needs_nothing_and_tls_alone_only_the_protocol():
    assert client_config({}) == client_config({"KAFKA_SECURITY_PROTOCOL": "PLAINTEXT"}) == {}
    assert client_config({"KAFKA_SECURITY_PROTOCOL": "SSL"}) == {"security.protocol": "SSL"}


def test_settings_that_cannot_work_are_refused_at_the_start():
    with pytest.raises(ValueError, match="KAFKA_SASL_PASSWORD"):
        client_config({**EVENT_HUBS, "KAFKA_SASL_PASSWORD": ""})
    with pytest.raises(ValueError, match="AWS_REGION"):
        client_config({"KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "KAFKA_SASL_MECHANISM": "AWS_MSK_IAM"})


def test_msk_iam_signs_a_token_for_the_region(monkeypatch):
    signer = types.ModuleType("aws_msk_iam_sasl_signer")
    signer.MSKAuthTokenProvider = types.SimpleNamespace(
        generate_auth_token=lambda region: (f"token-{region}", 1_790_000_000_500)
    )
    monkeypatch.setitem(sys.modules, "aws_msk_iam_sasl_signer", signer)
    env = {"KAFKA_SECURITY_PROTOCOL": "SASL_SSL", "KAFKA_SASL_MECHANISM": "AWS_MSK_IAM", "AWS_REGION": "us-east-1"}
    config = client_config(env)
    assert config["sasl.mechanism"] == "OAUTHBEARER" and "sasl.password" not in config
    assert config["oauth_cb"]("") == ("token-us-east-1", 1_790_000_000.5)


class FakeAdmin:
    def __init__(self, errors=None):
        self.errors, self.wanted, self.polled = errors or {}, [], False

    def poll(self, timeout):
        self.polled = True

    def create_topics(self, wanted, request_timeout):
        self.wanted = wanted

        def result(name):
            if name in self.errors:
                raise confluent_kafka.KafkaException(confluent_kafka.KafkaError(self.errors[name]))

        return {t.topic: types.SimpleNamespace(result=lambda t=t: result(t.topic)) for t in wanted}


def test_topics_makes_every_topic_with_its_dead_letters(monkeypatch):
    exists = confluent_kafka.KafkaError.TOPIC_ALREADY_EXISTS
    admin = FakeAdmin({"notam.raw.v1": exists})
    made_with = {}
    monkeypatch.setattr(confluent_kafka.admin, "AdminClient", lambda config: made_with.update(config) or admin)
    monkeypatch.setenv("KAFKA_BOOTSTRAP", "msk:9098")
    result = CliRunner().invoke(cli.app, ["topics"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    names = {n for t in contracts.topics() for n in (t, f"{t}.dlq")}
    assert out["existing"] == ["notam.raw.v1"] and set(out["created"]) == names - {"notam.raw.v1"}
    assert made_with["bootstrap.servers"] == "msk:9098" and admin.polled
    keep = {t.topic: t.config["retention.ms"] for t in admin.wanted}
    assert keep.pop("roster.changed.v1") == "-1" and set(keep.values()) == {"604800000"}
    assert {(t.num_partitions, t.replication_factor) for t in admin.wanted} == {(3, -1)}


def test_topics_fails_when_the_broker_refuses(monkeypatch):
    denied = FakeAdmin({"notam.raw.v1": confluent_kafka.KafkaError.TOPIC_AUTHORIZATION_FAILED})
    monkeypatch.setattr(confluent_kafka.admin, "AdminClient", lambda config: denied)
    assert CliRunner().invoke(cli.app, ["topics"]).exit_code == 1
