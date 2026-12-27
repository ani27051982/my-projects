#!/usr/bin/env python3
# Author: Animesh Kumar Dubey
"""Failure tests on the running platform: break one thing, watch what people and operators get.

Start the platform with docker-compose.yml, docker-compose.test.yml and docker-compose.faults.yml,
LIMIT_INVESTIGATIONS_COST=1 and TOKENS_PER_TENANT_HOUR=5000000. After every failure the same must be
true: people got a planned answer, nothing was lost or done twice, and the right alert reached the
mailbox.
Uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "e2e"))
from check_platform import points
from platform_client import (
    call,
    check,
    compose,
    investigation_input,
    open_case,
    progress,
    send_events,
    sign_in,
    sql,
    wait_for,
)

TOXIPROXY = "http://localhost:8474"
MODELS = "http://localhost:8010"
RUN = f"fault-{int(time.time())}"


def toxiproxy(method: str, path: str, body: dict | None = None) -> None:
    request = urllib.request.Request(f"{TOXIPROXY}{path}", method=method)
    # Toxiproxy refuses callers that look like a browser.
    request.add_header("User-Agent", "commerce-fault-tests")
    request.data = json.dumps(body).encode() if body is not None else None
    urllib.request.urlopen(request, timeout=10).close()


class Broken:
    """One connection that is cut, or that swallows every answer, until the block ends."""

    def __init__(self, name: str, silent: bool = False) -> None:
        self.name, self.silent = name, silent

    def __enter__(self) -> None:
        if self.silent:
            toxic = {
                "name": "silence",
                "type": "timeout",
                "stream": "downstream",
                "attributes": {"timeout": 0},
            }
            toxiproxy("POST", f"/proxies/{self.name}/toxics", toxic)
        else:
            toxiproxy("POST", f"/proxies/{self.name}", {"enabled": False})
        print(f"\n-- {self.name} {'does not answer' if self.silent else 'is cut'}", flush=True)

    def __exit__(self, *exc: object) -> None:
        if self.silent:
            toxiproxy("DELETE", f"/proxies/{self.name}/toxics/silence")
        else:
            toxiproxy("POST", f"/proxies/{self.name}", {"enabled": True})
        print(f"-- {self.name} is back", flush=True)


class Platform:
    def __init__(self) -> None:
        self.events = 0
        self.signed_in = 0.0

    @property
    def analyst(self) -> str:
        if time.time() - self.signed_in > 200:  # Tokens live for five minutes.
            self._analyst, self.signed_in = sign_in("analyst"), time.time()
        return self._analyst

    def send(self, count: int) -> None:
        """New events, each about another delivery."""
        first = self.events
        self.events += count
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        send_events(
            [
                {
                    "schemaVersion": 1,
                    "eventId": f"{RUN}-{number}",
                    "tenantId": "demo-retail",
                    "source": "carrier",
                    "disruptionType": "carrier_outage",
                    "entityId": "carrier-9",
                    "summary": f"Hub closed ({RUN})",
                    "occurredAt": now,
                    "correlationKey": f"{RUN}-{number}",
                }
                for number in range(first, self.events)
            ]
        )

    def stored(self) -> int:
        return int(sql(f"SELECT count(*) FROM case_event WHERE event_id LIKE '{RUN}-%'"))

    def investigate(self) -> tuple[str, str]:
        case = open_case(self.analyst, f"Investigation ({RUN})")["id"]
        path = f"/api/v1/cases/{case}/investigations"
        started = call("POST", path, self.analyst, investigation_input())
        check(started.status == 202, "an investigation was accepted")
        return case, started["id"]

    def result(self, case: str, investigation: str) -> dict:
        path = f"/api/v1/cases/{case}/investigations/{investigation}"
        return call("GET", path, self.analyst).body

    def alerts(self) -> list[dict]:
        return call("GET", "http://localhost:9093/api/v2/alerts?active=true").body

    def is_open(self, name: str) -> bool:
        return any(alert["labels"]["alertname"] == name for alert in self.alerts())

    def expect_alert(self, name: str, since: float, seconds: float = 240) -> None:
        """The alert started after ``since`` and the operators' newest mail about it says so."""

        def mailed() -> bool:
            active = [
                x
                for x in self.alerts()
                if x["labels"]["alertname"] == name
                and datetime.fromisoformat(x["startsAt"]).timestamp() >= since
            ]
            box = call("GET", "http://localhost:8025/api/v1/messages?limit=500").body["messages"]
            news = [m["Subject"] for m in box if name in m["Subject"]]
            return bool(active and news) and "FIRING" in news[0]

        wait_for(mailed, f"alert {name} was mailed", seconds, 2)


def triage_hangs(p: Platform) -> None:
    since = time.time()
    with Broken("agents", silent=True):
        p.send(60)
        began = time.monotonic()
        wait_for(lambda: p.stored() == p.events, "all events were stored without triage", 120)
        print(f"   after {time.monotonic() - began:.0f} s", flush=True)
        blank = f"event_id LIKE '{RUN}-%' AND triage_urgency IS NULL"
        check(int(sql(f"SELECT count(*) FROM case_event WHERE {blank}")) >= 60, "and say so")
        busy = call("GET", "/api/v1/cases", p.analyst)
        check(busy.status == 200, "the console works meanwhile")
        p.expect_alert("TriageBreakerOpen", since)

    def triaged() -> bool:
        p.send(1)
        time.sleep(2)
        newest = f"SELECT triage_urgency FROM case_event WHERE event_id = '{RUN}-{p.events - 1}'"
        return bool(sql(newest))

    wait_for(triaged, "new events are triaged again", 90)


def first_model_fails(p: Platform) -> None:
    print("\n-- the first model answers with errors", flush=True)
    since = time.time()
    before = call("GET", f"{MODELS}/calls").body
    call("POST", f"{MODELS}/control/agent-primary", body={"status": 503})
    try:
        case, investigation = p.investigate()
        *_, (_, end) = progress(case, investigation, p.analyst)
        check(end == "DONE", "the second model finished the investigation")
        now = call("GET", f"{MODELS}/calls").body
        tried = now["agent-primary"] - before.get("agent-primary", 0)
        used = now["agent-backup"] - before.get("agent-backup", 0)
        check(used >= 5, f"it answered {used} calls")
        check(tried < used, f"and the first model was left alone after {tried} failures")
        p.expect_alert("ModelFailover", since)
        call("POST", f"{MODELS}/control/agent-backup", body={"status": 503})
        case, investigation = p.investigate()
        *_, (_, end) = progress(case, investigation, p.analyst)
        failed = p.result(case, investigation)
        check(
            end == "FAILED" and failed["errorCode"] == "MODEL_UNAVAILABLE",
            "with both models down it ends at once and says why",
        )
    finally:
        for name in ("agent-primary", "agent-backup"):
            call("POST", f"{MODELS}/control/{name}", body={})
    print("-- both models are back", flush=True)
    before = call("GET", f"{MODELS}/calls")["agent-primary"]

    def works() -> bool:
        case, investigation = p.investigate()
        *_, (_, end) = progress(case, investigation, p.analyst)
        # The first model rests for 30 seconds after its failures, and the second one steps in.
        return end == "DONE" and call("GET", f"{MODELS}/calls")["agent-primary"] > before

    wait_for(works, "investigations work again, with the first model", 120, 10)


def worker_killed(p: Platform) -> None:
    calls = lambda: call("GET", f"{MODELS}/calls")["agent-primary"]  # noqa: E731
    before = calls()
    case, investigation = p.investigate()
    *_, (_, end) = progress(case, investigation, p.analyst)
    needed = calls() - before
    check(end == "DONE" and needed > 1, f"undisturbed, this case needs {needed} model calls")

    since = time.time()
    before = calls()
    # A second for every answer, so that there is a middle to kill the worker in.
    call("POST", f"{MODELS}/control/agent-primary", body={"delay_seconds": 1})
    case, investigation = p.investigate()
    steps = progress(case, investigation, p.analyst)
    for _ in range(3):
        next(steps)
    compose("kill", "-s", "KILL", "investigation-worker")
    print("\n-- the worker is killed in the middle", flush=True)
    done = calls() - before
    check(0 < done < needed, f"{done} calls were made by then")
    p.expect_alert("ServiceDown", since)
    check(
        p.result(case, investigation)["status"] == "RUNNING", "the console still shows it as open"
    )
    call("POST", f"{MODELS}/control/agent-primary", body={})
    compose("start", "investigation-worker")
    print("-- a worker is back", flush=True)
    wait_for(
        lambda: p.result(case, investigation)["status"] == "DONE", "the same run finished", 120
    )
    total = calls() - before
    check(total <= needed + 4, f"finished steps were not paid for again ({total} calls)")
    seen = [json.loads(data)["seq"] for name, data in progress(case, investigation, p.analyst)
            if name == "step"]  # fmt: skip
    check(seen == list(range(1, len(seen) + 1)), "and no step is missing or shown twice")


def index_cut(p: Platform) -> None:
    path = "/api/v1/knowledge/documents"
    body = {"sourceId": RUN, "title": "Fault test", "category": "carrier_policy"}

    def status(version: int) -> str:
        found = call("GET", path, p.analyst).body
        return next(x["status"] for x in found if (x["sourceId"], x["version"]) == (RUN, version))

    first = call("POST", path, p.analyst, body | {"text": "Use carrier A."})
    check(first.status == 202, "a document was uploaded")
    wait_for(lambda: status(1) == "ACTIVE", "and came into use", 60)
    since = time.time()
    with Broken("qdrant"):
        call("POST", path, p.analyst, body | {"text": "Use carrier B."})
        p.expect_alert("KnowledgeSagaStuck", since)
        check(status(1) == "ACTIVE", "the old version stays in use")
        check(status(2) == "PENDING", "the new one waits for another try")
    wait_for(lambda: status(2) in ("ACTIVE", "FAILED"), "the upload came to an end", 240)
    in_use = 2 if status(2) == "ACTIVE" else 1
    wait_for(lambda: points(RUN) == [(in_use, True)], f"the index holds version {in_use} alone", 30)
    check(status(1) == ("REPLACED" if in_use == 2 else "ACTIVE"), "and the database agrees")


def kafka_cut(p: Platform) -> None:
    since = time.time()
    with Broken("kafka"):
        case, investigation = p.investigate()
        check(p.result(case, investigation)["status"] == "QUEUED", "it waits, and nothing is lost")
        p.expect_alert("OutboxNotDraining", since)
    wait_for(
        lambda: p.result(case, investigation)["status"] == "DONE",
        "it ran once Kafka was back",
        180,
    )
    p.send(5)
    wait_for(lambda: p.stored() == p.events, "and events are read again", 60)


# Each scenario with the alert that it waits for.
SCENARIOS = {
    "triage": (triage_hangs, "TriageBreakerOpen"),
    "model": (first_model_fails, "ModelFailover"),
    "worker": (worker_killed, "ServiceDown"),
    "index": (index_cut, "KnowledgeSagaStuck"),
    "kafka": (kafka_cut, "OutboxNotDraining"),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", choices=list(SCENARIOS), nargs="*")
    args = parser.parse_args()
    platform = Platform()
    for name in args.only or SCENARIOS:
        scenario, alert = SCENARIOS[name]
        # An alert that is still open from before would not be mailed again. Others may stay open:
        # InvestigationsFailing looks back 15 minutes, longer than the wait here.
        wait_for(lambda a=alert: not platform.is_open(a), f"{alert} is not open", 420, 3)
        scenario(platform)
    print("\nAll failure tests passed.")


if __name__ == "__main__":
    main()
