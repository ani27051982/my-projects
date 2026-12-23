#!/usr/bin/env python3
"""End-to-end check of CrewOps on the Docker Compose stack: replay a simulated disruption day and follow it.

With `docker compose up` running in deploy/compose, this script
  1. signs in to Keycloak as test users (the crewops-e2e client, development only),
  2. starts the replay through the `replay` profile's one-shot job,
  3. waits for flight status, delay forecasts and risk items on Kafka,
  4. waits for the risk board behind the api-gateway and for a scenario with recovery options
     (opening one as scheduler-1 if the risk engine has not),
  5. approves the best option as dispatcher-1 (a different person, as the four-eyes rule wants),
     checks that a repeated approval with the same Idempotency-Key replays the first answer,
  6. checks that roster.changed.v1 carries the change, and
  7. writes a briefing through the gateway and finds it again, with briefing.ready.v1 on Kafka.

Only the Python standard library is used. Exit code 0 when every check passed; otherwise a summary of what
failed. Settings come from the environment: GATEWAY_URL, KEYCLOAK_URL, CREWOPS_DEV_PASSWORD, COMPOSE_DIR,
E2E_TIMEOUT (seconds, default 900), E2E_SKIP_REPLAY=1 to follow a replay that is already running.

"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
GATEWAY = os.environ.get("GATEWAY_URL", "http://localhost:8080").rstrip("/")
KEYCLOAK = os.environ.get("KEYCLOAK_URL", "http://localhost:8180").rstrip("/")
REALM = os.environ.get("KEYCLOAK_REALM", "crewops")
PASSWORD = os.environ.get("CREWOPS_DEV_PASSWORD", "dev-only-password")
COMPOSE_DIR = Path(os.environ.get("COMPOSE_DIR", HERE.parent.parent / "deploy" / "compose"))
TIMEOUT = float(os.environ.get("E2E_TIMEOUT", "900"))
POLL = float(os.environ.get("E2E_POLL", "5"))
SHIFT = os.environ.get("E2E_SHIFT", "e2e-ORD-PM")


@dataclass
class Report:
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def ok(self, name: str, detail: str = "") -> None:
        self.passed.append(name)
        print(f"PASS  {name}{f' ({detail})' if detail else ''}", flush=True)

    def fail(self, name: str, detail: str) -> None:
        self.failed.append(f"{name}: {detail}")
        print(f"FAIL  {name}: {detail}", flush=True)


class Http:
    """Tiny JSON client. Returns (status, body); never raises for HTTP errors."""

    def __init__(self, base: str) -> None:
        self.base = base

    def call(
        self,
        method: str,
        path: str,
        token: str | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
        form: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        url = path if path.startswith("http") else f"{self.base}{path}"
        data: bytes | None = None
        sent = {"Accept": "application/json", **(headers or {})}
        if token:
            sent["Authorization"] = f"Bearer {token}"
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            sent["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=sent)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, _json(response.read())
        except urllib.error.HTTPError as error:
            return error.code, _json(error.read())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            return 0, {"error": str(error)}


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return raw.decode(errors="replace")


def wait_for(what: str, check: Callable[[], Any], timeout: float = TIMEOUT) -> Any:
    """Calls check until it returns something truthy or the time is up."""
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        try:
            last = check()
        except Exception as error:  # noqa: BLE001 - keep polling through transient failures
            last = None
            print(f"      {what}: {error}", flush=True)
        if last:
            return last
        time.sleep(POLL)
    raise TimeoutError(f"no {what} within {int(timeout)} s")


def token_for(user: str) -> str:
    status, body = Http(KEYCLOAK).call(
        "POST",
        f"/realms/{REALM}/protocol/openid-connect/token",
        form={"grant_type": "password", "client_id": "crewops-e2e", "username": user, "password": PASSWORD},
    )
    if status != 200 or not isinstance(body, dict) or "access_token" not in body:
        raise RuntimeError(f"Keycloak refused {user}: {status} {body}")
    return str(body["access_token"])


def compose(*args: str, check: bool = True, timeout: float = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", *args], cwd=COMPOSE_DIR, text=True, capture_output=True, check=check, timeout=timeout
    )


def topic_messages(topic: str, limit: int = 5) -> list[dict[str, Any]]:
    """Up to `limit` records from the start of a topic, read with rpk inside the Redpanda container."""
    result = compose(
        "exec",
        "-T",
        "redpanda",
        "rpk",
        "topic",
        "consume",
        topic,
        "--offset",
        "start",
        "--num",
        str(limit),
        "--format",
        "json",
        "--fetch-max-wait",
        "2s",
        check=False,
        timeout=60,
    )
    records = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        record = json.loads(line)
        value = record.get("value")
        try:
            record["value"] = json.loads(value) if isinstance(value, str) else value
        except ValueError:
            pass
        records.append(record)
    return records


def topic_has_messages(topic: str) -> Callable[[], list[dict[str, Any]]]:
    return lambda: topic_messages(topic, 1)


def main() -> int:
    report = Report()
    gateway = Http(GATEWAY)

    # 0. The stack is up and the gateway checks tokens.
    try:
        wait_for("ready gateway", lambda: gateway.call("GET", "/actuator/health/readiness")[0] == 200, timeout=300)
        status, _ = gateway.call("GET", "/api/v1/risks")
        if status == 401:
            report.ok("gateway refuses a call without a token")
        else:
            report.fail("gateway refuses a call without a token", f"got {status}")
        scheduler, dispatcher = token_for("scheduler-1"), token_for("dispatcher-1")
        report.ok("Keycloak signs in scheduler-1 and dispatcher-1")
    except Exception as error:  # noqa: BLE001
        report.fail("stack and sign-in", str(error))
        return summary(report)

    # 1. Replay one simulated day.
    if os.environ.get("E2E_SKIP_REPLAY") != "1":
        result = compose("--profile", "replay", "run", "--rm", "replay-day", check=False)
        if result.returncode == 0:
            report.ok("replay started", result.stdout.strip().splitlines()[-1][:160] if result.stdout.strip() else "")
        else:
            report.fail("replay started", (result.stderr or result.stdout)[-400:])
            return summary(report)

    # 2. The live path on Kafka.
    for topic, name in (
        ("flight.status.v1", "flight status events"),
        ("delay.forecast.v1", "delay forecasts"),
        ("risk.items.v1", "risk items"),
    ):
        try:
            records = wait_for(name, topic_has_messages(topic))
            report.ok(f"{name} on {topic}", f"{len(records)} record(s) read")
        except TimeoutError as error:
            report.fail(f"{name} on {topic}", str(error))

    # 3. The risk board through the gateway.
    board: dict[str, Any] = {}
    try:

        def risk_board() -> dict[str, Any] | None:
            status, body = gateway.call("GET", "/api/v1/risks", dispatcher)
            return body if status == 200 and isinstance(body, dict) and body.get("items") else None

        board = wait_for("risk board with items", risk_board)
        report.ok("risk board behind the gateway", f"run {board.get('run_id')}, {len(board['items'])} crews")
    except TimeoutError as error:
        report.fail("risk board behind the gateway", str(error))

    # 4. A scenario with recovery options (opened by scheduler-1 if the risk engine has not opened one).
    scenario_id = None
    try:

        def ready_scenario() -> str | None:
            status, body = gateway.call("GET", "/api/v1/scenarios?limit=50", dispatcher)
            if status != 200 or not isinstance(body, list):
                return None
            ready = [s for s in body if s.get("status") == "OPTIONS_READY"]
            return str(ready[0]["scenario_id"]) if ready else None

        scenario_id = wait_for("scenario with options", ready_scenario, timeout=min(120, TIMEOUT))
    except TimeoutError:
        items = board.get("items") or []
        if items:
            cluster = items[0]["cluster_id"]
            risks = [i for i in items if i["cluster_id"] == cluster]
            status, body = gateway.call(
                "POST",
                "/api/v1/scenarios",
                scheduler,
                {
                    "cluster_id": cluster,
                    "crew_ids": sorted({r["crew_id"] for r in risks}),
                    "risk_ids": [r["risk_id"] for r in risks],
                },
            )
            print(f"      opened a scenario for {cluster}: {status}", flush=True)
        try:
            scenario_id = wait_for("scenario with options", ready_scenario)
        except TimeoutError as error:
            report.fail("recovery options", str(error))
    if scenario_id:
        status, detail = gateway.call("GET", f"/api/v1/scenarios/{urllib.parse.quote(scenario_id)}", dispatcher)
        options = (detail or {}).get("options", []) if isinstance(detail, dict) else []
        if status == 200 and options:
            report.ok("recovery options", f"{len(options)} plan(s) for {scenario_id}")
            records = topic_messages("recovery.options.v1", 1)
            (report.ok if records else report.fail)("recovery.options.v1 on Kafka", f"{len(records)} record(s)")
            approve(gateway, dispatcher, scenario_id, options, report)
        else:
            report.fail("recovery options", f"{status} {str(detail)[:200]}")

    # 5. A briefing written and read back through the gateway.
    status, made = gateway.call("POST", "/briefings", dispatcher, {"shift_id": SHIFT, "audience": "dispatcher"})
    if status == 200 and isinstance(made, dict) and made.get("text"):
        report.ok("briefing written", f"version {made.get('version')}, grounded={made.get('grounded')}")
        status, listed = gateway.call("GET", f"/briefings?shift_id={urllib.parse.quote(SHIFT)}", dispatcher)
        found = (
            status == 200 and isinstance(listed, list) and any(b.get("version") == made.get("version") for b in listed)
        )
        (report.ok if found else report.fail)("briefing listed for the shift", f"{status}")
        try:
            wait_for("briefing.ready.v1 record", topic_has_messages("briefing.ready.v1"), timeout=120)
            report.ok("briefing.ready.v1 on Kafka")
        except TimeoutError as error:
            report.fail("briefing.ready.v1 on Kafka", str(error))
    else:
        report.fail("briefing written", f"{status} {str(made)[:200]}")

    return summary(report)


def approve(gateway: Http, dispatcher: str, scenario_id: str, options: list[dict[str, Any]], report: Report) -> None:
    best = sorted(options, key=lambda o: o.get("rank", 99))[0]
    key = f"e2e-{uuid.uuid4()}"
    path = f"/api/v1/scenarios/{urllib.parse.quote(scenario_id)}/approve"
    status, result = gateway.call("POST", path, dispatcher, {"option_id": best["option_id"]}, {"Idempotency-Key": key})
    if status == 409 and isinstance(result, dict) and result.get("resolve_required"):
        print("      the roster moved; asking for new plans and approving again", flush=True)
        gateway.call("POST", f"/api/v1/scenarios/{urllib.parse.quote(scenario_id)}/resolve", dispatcher)
        report.fail("approval applied", "roster version moved (409); re-solve requested")
        return
    if status == 200 and isinstance(result, dict) and result.get("outcome") == "APPLIED":
        report.ok("approval applied", f"roster version {result.get('roster_version')}")
    else:
        report.fail("approval applied", f"{status} {str(result)[:300]}")
        return
    again_status, again = gateway.call(
        "POST", path, dispatcher, {"option_id": best["option_id"]}, {"Idempotency-Key": key}
    )
    replayed = (
        again_status == 200
        and isinstance(again, dict)
        and again.get("replayed") is True
        and again.get("decision_id") == result.get("decision_id")
    )
    (report.ok if replayed else report.fail)("repeated approval replays the first decision", f"{again_status}")
    try:
        wait_for("roster.changed.v1 record", topic_has_messages("roster.changed.v1"), timeout=120)
        report.ok("roster change on roster.changed.v1")
    except TimeoutError as error:
        report.fail("roster change on roster.changed.v1", str(error))


def summary(report: Report) -> int:
    print(f"\n{len(report.passed)} passed, {len(report.failed)} failed", flush=True)
    for line in report.failed:
        print(f"  - {line}", flush=True)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
