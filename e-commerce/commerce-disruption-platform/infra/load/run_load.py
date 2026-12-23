#!/usr/bin/env python3
# Author: Animesh Kumar Dubey
"""Load test on the running platform: people and events together, then many investigations at once.

Start the platform with the test ports, LIMIT_INVESTIGATIONS_COST=1 and
TOKENS_PER_TENANT_HOUR=5000000. They lift the limits of five investigations a minute and of model
tokens an hour for this test. Afterwards the database must show that every case and every event was
stored once. WARMUP, NORMAL and PEAK set the length of the three stages.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "e2e"))
from platform_client import (
    KEYCLOAK,
    ROOT,
    browser_sign_in,
    call,
    check,
    investigation_input,
    metric,
    open_case,
    sign_in,
    sql,
    wait_for,
)

RUN = f"load-{int(time.time())}"
USERS = 40
INVESTIGATIONS = 30
EVENTS_A_SECOND = 50


def seconds(name: str, default: str) -> int:
    value = os.environ.setdefault(name, default)
    return int(value[:-1]) * (60 if value.endswith("m") else 1)


def make_users() -> list[dict]:
    """Forty analysts in the local realm, because the limits count per person."""
    form = "grant_type=password&client_id=admin-cli&username=admin&password=admin-local-only"
    admin = subprocess.run(
        ["curl", "-sf", "-d", form, f"{KEYCLOAK}/realms/master/protocol/openid-connect/token"],
        capture_output=True,
        text=True,
        check=True,
    )
    token = json.loads(admin.stdout)["access_token"]
    base = f"{KEYCLOAK}/admin/realms/commerce"
    role = call("GET", f"{base}/roles/OPS_ANALYST", token).body

    def one(number: int) -> dict:
        name = f"load-{number}"
        credentials = [{"type": "password", "value": "local-load-only", "temporary": False}]
        user = {
            "username": name,
            "enabled": True,
            "email": f"{name}@example.invalid",
            "emailVerified": True,
            "firstName": "Load",
            "lastName": f"Test {number}",
            "credentials": credentials,
        }
        made = call("POST", f"{base}/users", token, user)
        check(made.status in (201, 409), f"user {name} exists ({made.status})", quiet=True)
        user_id = call("GET", f"{base}/users?exact=true&username={name}", token).body[0]["id"]
        call("POST", f"{base}/users/{user_id}/role-mappings/realm", token, [role])
        return {"refresh": browser_sign_in(name, "local-load-only")["refresh_token"]}

    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, range(USERS)))


class Events:
    """A steady stream of events into Kafka. One in fifty is sent twice, as real sources do."""

    def __init__(self) -> None:
        self.sent = 0
        command = ["exec", "-T", "kafka", "rpk", "topic", "produce", "commerce.operational-events"]
        self.producer = subprocess.Popen(
            ["docker", "compose", *command],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            text=True,
        )

    def send(self, rate: int, duration: float) -> None:
        started = time.monotonic()
        count = 0
        while (now := time.monotonic() - started) < duration:
            while count < now * rate:
                self._one()
                count += 1
            self.producer.stdin.flush()
            time.sleep(0.05)

    def _one(self) -> None:
        self.sent += 1
        event = {
            "schemaVersion": 1,
            "eventId": f"{RUN}-{self.sent}",
            "tenantId": "demo-retail",
            "source": "carrier",
            "disruptionType": "carrier_outage",
            "entityId": f"carrier-{random.randrange(50)}",
            "summary": "Hub closed, deliveries are late",
            "occurredAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "correlationKey": f"{RUN}-{random.randrange(500)}",
        }
        line = json.dumps(event) + "\n"
        self.producer.stdin.write(line * (2 if self.sent % 50 == 0 else 1))

    def finish(self) -> None:
        self.producer.stdin.close()
        check(self.producer.wait(60) == 0, f"{self.sent} events went into Kafka")


def people_and_events(results: Path) -> None:
    warmup, normal, peak = seconds("WARMUP", "30s"), seconds("NORMAL", "3m"), seconds("PEAK", "1m")
    events = Events()
    stream = threading.Thread(
        target=lambda: [
            events.send(EVENTS_A_SECOND, warmup + normal),
            events.send(EVENTS_A_SECOND * 3, peak),
        ]
    )
    stream.start()
    k6 = subprocess.run(
        ["docker", "run", "--rm", "--network", "host", "-e", "WARMUP", "-e", "NORMAL", "-e", "PEAK",
         "-e", f"RUN={RUN}", "-v", f"{Path(__file__).parent}:/load:ro", "-v", f"{results}:/results",
         "grafana/k6:2.4.0", "run", "--quiet", "/load/users.js"]
    )  # fmt: skip
    stream.join()
    ended = time.monotonic()
    events.finish()
    stored = f"SELECT count(*) FROM case_event WHERE event_id LIKE '{RUN}-%'"
    wait_for(lambda: int(sql(stored)) >= events.sent, "all events were stored", 300)
    print(f"   the last one {time.monotonic() - ended:.0f} s after the stream ended")
    check(int(sql(stored)) == events.sent, "each of them once")
    opened = json.loads((results / "summary.json").read_text())["opened"]
    kept = int(sql(f"SELECT count(*) FROM disruption_case WHERE summary = 'Supplier late ({RUN})'"))
    check(kept == opened, f"all {opened} cases people opened were stored once ({kept})")
    waiting = "SELECT count(*) FROM outbox_event WHERE sent_at IS NULL"
    wait_for(lambda: sql(waiting) == "0", "the outbox is empty", 120)
    check(k6.returncode == 0, "the answers came in time")


def many_investigations() -> None:
    analyst = sign_in("analyst")
    cases = [open_case(analyst, f"Investigation {n} ({RUN})")["id"] for n in range(INVESTIGATIONS)]
    events = Events()
    stream = threading.Thread(target=lambda: events.send(10, 45))
    stream.start()

    def start(case: str) -> int:
        path = f"/api/v1/cases/{case}/investigations"
        return call("POST", path, analyst, investigation_input()).status

    with ThreadPoolExecutor(INVESTIGATIONS) as pool:
        codes = list(pool.map(start, cases))
    check(set(codes) == {202}, f"{INVESTIGATIONS} investigations were accepted at once")
    ids = ",".join(f"'{case}'" for case in cases)
    ours = f"FROM investigation WHERE case_id IN ({ids})"
    unfinished = f"SELECT count(*) {ours} AND finished_at IS NULL"
    began = time.monotonic()
    wait_for(lambda: sql(unfinished) == "0", "all of them ended", 600, 2)
    print(f"   after {time.monotonic() - began:.0f} s")
    results = sql(f"SELECT status, count(*) {ours} GROUP BY 1")
    check(results == f"DONE|{INVESTIGATIONS}", f"each with a result ({results})")
    stream.join()
    events.finish()
    slowest = (
        "histogram_quantile(0.95, sum by (le) (increase("
        'resilience4j_circuitbreaker_calls_milliseconds_bucket{name="triage"}[2m])))'
    )
    found = wait_for(lambda: metric(slowest), "triage was measured", 60)
    took = float(found[0]["value"][1])
    check(took < 1000, f"and triage stayed fast: 95% under {took:.0f} ms")


def main() -> None:
    only = sys.argv[1:] or ["people", "investigations"]
    if "people" in only:
        with tempfile.TemporaryDirectory() as folder:
            results = Path(folder)
            results.chmod(0o777)
            (results / "users.json").write_text(json.dumps(make_users()))
            (results / "users.json").chmod(0o644)
            people_and_events(results)
    if "investigations" in only:
        many_investigations()
    print("\nLoad test passed.")


if __name__ == "__main__":
    main()
