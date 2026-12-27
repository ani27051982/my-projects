#!/usr/bin/env python3
"""End-to-end check of CrewOps: replay a simulated disruption day and follow it through every service.

With the stack up (Docker Compose, or the infrastructure in Compose and the services as host processes, see
run_local.sh), this script
  1. signs in to Keycloak as test users (the crewops-e2e client, development only),
  2. seeds roster-service with the simulated roster the risk engine and the solver use (`crewops roster seed`),
  3. starts the replay (the `replay` profile's one-shot job, or POST to ingest-service when E2E_REPLAY_URL is set),
  4. waits on Kafka for flight status, graph snapshots, delay forecasts and risk items, all made by the services'
     own consumers, and for the risk board behind the api-gateway,
  5. waits for a scenario that crew-ops-api opened from the risk items and that recovery-solver answered with
     options (opening one as scheduler-1 only if none appears), then approves the best plan that changes the
     roster as controller-1 and checks that a repeated approval with the same Idempotency-Key replays the answer,
  6. checks roster.changed.v1 and the change in roster-service's tables (roster.applied_option, roster.assignment),
  7. puts one raw NOTAM on notam.raw.v1 and waits for notam-service's notam.parsed.v1,
  8. waits for the briefing that briefing-service wrote from the bus (briefing.ready.v1) and reads it through the
     gateway, then writes one more on request and finds it again.

Only the Python standard library is used. Exit code 0 when every check passed; otherwise a summary of what
failed. Settings come from the environment: GATEWAY_URL, KEYCLOAK_URL, CREWOPS_DEV_PASSWORD, COMPOSE_DIR,
E2E_TIMEOUT (seconds, default 900), E2E_SKIP_REPLAY=1 to follow a replay that is already running,
E2E_REPLAY_URL (ingest-service's /replay, for host-process runs), REPLAY_SPEED, REPLAY_DAY, STORM_HUB,
E2E_SEED_CMD (the seed command; default `docker compose exec -T ingest-service crewops roster seed`, "skip" to skip),
POSTGRES_USER.

"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import os
import re
import shlex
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
REPLAY_URL = os.environ.get("E2E_REPLAY_URL", "")
SEED_CMD = os.environ.get("E2E_SEED_CMD", "")
PG_USER = os.environ.get("POSTGRES_USER", "crewops")
TOKEN_REFRESH_S = float(os.environ.get("E2E_TOKEN_REFRESH_S", "240"))
SAFE_ID = re.compile(r"^[A-Za-z0-9:._-]{1,200}$")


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
        token: str | Callable[[], str] | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
        form: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        url = path if path.startswith("http") else f"{self.base}{path}"
        data: bytes | None = None
        sent = {"Accept": "application/json", **(headers or {})}
        if callable(token):
            token = token()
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


class Token:
    """A user's access token, fetched again once it is older than TOKEN_REFRESH_S (Keycloak's tokens live five
    minutes, and a whole run takes longer)."""

    def __init__(self, user: str) -> None:
        self.user = user
        self.value = ""
        self.at = 0.0

    def __call__(self) -> str:
        if not self.value or time.monotonic() - self.at > TOKEN_REFRESH_S:
            self.value, self.at = token_for(self.user), time.monotonic()
        return self.value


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
    """Up to `limit` records from the start of a topic, read with rpk inside the Redpanda container. The range ends
    at the topic's end when the command starts, so an empty or short topic answers at once instead of waiting.
    rpk prints each record as indented JSON, so the output is read as a stream of JSON documents."""
    result = compose(
        "exec",
        "-T",
        "redpanda",
        "rpk",
        "topic",
        "consume",
        topic,
        "--offset",
        ":end",
        "--num",
        str(limit),
        "--format",
        "json",
        check=False,
        timeout=60,
    )
    records, decoder, text, at = [], json.JSONDecoder(), result.stdout, 0
    while True:
        start = text.find("{", at)
        if start < 0:
            break
        try:
            record, at = decoder.raw_decode(text, start)
        except ValueError:
            break
        value = record.get("value") if isinstance(record, dict) else None
        if isinstance(value, str):
            try:
                record["value"] = json.loads(value)
            except ValueError:
                pass
        records.append(record)
    return records


def topic_has_messages(topic: str) -> Callable[[], list[dict[str, Any]]]:
    return lambda: topic_messages(topic, 1)


def topic_find(topic: str, match: Callable[[dict[str, Any]], bool], limit: int = 200) -> list[dict[str, Any]]:
    """Records of a topic (up to `limit` from the start) whose JSON value satisfies `match`."""
    return [r for r in topic_messages(topic, limit) if isinstance(r.get("value"), dict) and match(r["value"])]


def psql(sql: str) -> list[list[str]]:
    """Rows of a query run with psql inside the PostgreSQL container (fields split on |)."""
    result = compose("exec", "-T", "postgres", "psql", "-U", PG_USER, "-d", "crewops", "-tAc", sql, timeout=60)
    return [line.split("|") for line in result.stdout.splitlines() if line.strip()]


def seed_roster(report: Report) -> bool:
    if SEED_CMD == "skip":
        return True
    command = shlex.split(SEED_CMD) if SEED_CMD else None
    if command is None:
        result = compose("exec", "-T", "ingest-service", "crewops", "roster", "seed", check=False)
    else:
        result = subprocess.run(command, text=True, capture_output=True, check=False, timeout=600)
    last = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
    if result.returncode == 0 and '"seeded"' in last:
        report.ok("roster-service seeded with the simulated roster", last[:160])
        return True
    report.fail("roster-service seeded with the simulated roster", (result.stderr or result.stdout)[-400:])
    return False


def start_replay(report: Report) -> bool:
    body = {
        "seed": 7,
        "day": int(os.environ.get("REPLAY_DAY", "0")),
        "speed": float(os.environ.get("REPLAY_SPEED", "10")),
        "storm_hub": os.environ.get("STORM_HUB", "ORD"),
    }
    if REPLAY_URL:
        status, answer = Http(REPLAY_URL).call("POST", REPLAY_URL, token=Token("scheduler-1"), body=body)
        ok, detail = status == 200, f"{status} {str(answer)[:160]}"
    else:
        result = compose("--profile", "replay", "run", "--rm", "replay-day", check=False)
        ok = result.returncode == 0
        detail = (
            (result.stdout.strip().splitlines() or [""])[-1][:160] if ok else (result.stderr or result.stdout)[-400:]
        )
    (report.ok if ok else report.fail)("replay started", detail)
    return ok


def main() -> int:
    report = Report()
    gateway = Http(GATEWAY)
    started = time.monotonic()

    def took() -> str:
        return f"{time.monotonic() - started:.0f} s after the start"

    # 0. The stack is up and the gateway checks tokens.
    try:
        wait_for("ready gateway", lambda: gateway.call("GET", "/actuator/health/readiness")[0] == 200, timeout=300)
        status, _ = gateway.call("GET", "/api/v1/risks")
        if status == 401:
            report.ok("gateway refuses a call without a token")
        else:
            report.fail("gateway refuses a call without a token", f"got {status}")
        scheduler, controller = Token("scheduler-1"), Token("controller-1")
        scheduler(), controller()
        report.ok("Keycloak signs in scheduler-1 and controller-1")
    except Exception as error:  # noqa: BLE001
        report.fail("stack and sign-in", str(error))
        return summary(report)

    # 1. The simulated roster in roster-service, then one simulated day.
    if not seed_roster(report):
        return summary(report)
    if os.environ.get("E2E_SKIP_REPLAY") != "1" and not start_replay(report):
        return summary(report)

    # 2. The live path on Kafka: every step after flight status is a service consuming the one before.
    for topic, name in (
        ("flight.status.v1", "flight status events"),
        ("network.snapshot.v1", "graph snapshots"),
        ("delay.forecast.v1", "delay forecasts"),
        ("risk.items.v1", "risk items"),
    ):
        try:
            records = wait_for(name, topic_has_messages(topic))
            report.ok(f"{name} on {topic}", f"{len(records)} record(s) read, {took()}")
        except TimeoutError as error:
            report.fail(f"{name} on {topic}", str(error))

    # 3. The risk board through the gateway.
    board: dict[str, Any] = {}
    try:

        def risk_board() -> dict[str, Any] | None:
            status, body = gateway.call("GET", "/api/v1/risks", controller)
            return body if status == 200 and isinstance(body, dict) and body.get("items") else None

        board = wait_for("risk board with items", risk_board)
        report.ok("risk board behind the gateway", f"run {board.get('run_id')}, {len(board['items'])} item(s)")
    except TimeoutError as error:
        report.fail("risk board behind the gateway", str(error))

    # 4. A scenario with a plan that changes the roster: crew-ops-api opens it from risk.items.v1 and the solver
    #    answers recovery.requested.v1 (scheduler-1 opens one only if none appears).
    found: tuple[str, dict[str, Any]] | None = None
    try:
        found = wait_for(
            "scenario with a roster-changing plan", lambda: ready_plan(gateway, controller), timeout=min(180, TIMEOUT)
        )
        report.ok("scenario opened from risk items and answered by the solver", f"{found[0]}, {took()}")
    except TimeoutError:
        open_scenario(gateway, scheduler, board)
        try:
            found = wait_for("scenario with a roster-changing plan", lambda: ready_plan(gateway, controller))
            report.ok("scenario answered by the solver", f"{found[0]} (opened by scheduler-1), {took()}")
        except TimeoutError as error:
            report.fail("recovery options", str(error))
    if found:
        scenario_id, option = found
        records = topic_find("recovery.options.v1", lambda v: v.get("scenario_id") == scenario_id)
        (report.ok if records else report.fail)("recovery.options.v1 on Kafka", f"{len(records)} record(s)")
        approve(gateway, controller, scenario_id, option, report)

    # 5. A raw NOTAM on the bus is parsed by notam-service's consumer.
    check_notam(report)

    # 6. The briefing briefing-service wrote from the bus, then one written on request.
    try:
        ready = wait_for("briefing.ready.v1 record", topic_has_messages("briefing.ready.v1"), timeout=min(300, TIMEOUT))
        shift = ready[0]["value"]["shift_id"]
        status, listed = gateway.call("GET", f"/briefings?shift_id={urllib.parse.quote(shift)}", controller)
        found_auto = status == 200 and isinstance(listed, list) and len(listed) > 0
        (report.ok if found_auto else report.fail)(
            "briefing written from the bus and read through the gateway", f"shift {shift}, {status}, {took()}"
        )
    except TimeoutError as error:
        report.fail("briefing written from the bus", str(error))
    status, made = gateway.call("POST", "/briefings", controller, {"shift_id": SHIFT, "audience": "dispatcher"})
    if status == 200 and isinstance(made, dict) and made.get("text"):
        report.ok("briefing written on request", f"version {made.get('version')}, grounded={made.get('grounded')}")
        status, listed = gateway.call("GET", f"/briefings?shift_id={urllib.parse.quote(SHIFT)}", controller)
        found_made = (
            status == 200 and isinstance(listed, list) and any(b.get("version") == made.get("version") for b in listed)
        )
        (report.ok if found_made else report.fail)("briefing listed for the shift", f"{status}")
    else:
        report.fail("briefing written on request", f"{status} {str(made)[:200]}")

    return summary(report)


E2E_NOTAM = (
    "Z9001/26 NOTAMN\nQ) KZNY/QMRLC/IV/NBO/A/000/999/4038N07347W005\n"
    "A) KJFK B) 2606011400 C) 2606012000\nE) RWY 22R/04L CLSD DUE TO MAINT"
)


def check_notam(report: Report) -> None:
    """Produce one notam.raw.v1 with rpk and wait for notam-service's notam.parsed.v1 (or its review queue)."""
    event = {
        "event_id": f"e2e-{uuid.uuid4()}",
        "occurred_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "notam_id": "Z9001/26",
        "station": "JFK",
        "text": E2E_NOTAM,
    }
    produced = subprocess.run(
        ["docker", "compose", "exec", "-T", "redpanda", "rpk", "topic", "produce", "notam.raw.v1", "-k", "Z9001/26"],
        cwd=COMPOSE_DIR,
        input=json.dumps(event) + "\n",
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if produced.returncode != 0:
        report.fail("NOTAM parsed from notam.raw.v1", produced.stderr[-300:])
        return
    try:
        parsed = wait_for(
            "notam.parsed.v1 for Z9001/26",
            lambda: topic_find("notam.parsed.v1", lambda v: v.get("notam_id") == "Z9001/26"),
            timeout=120,
        )
        value = parsed[0]["value"]
        report.ok("NOTAM parsed from notam.raw.v1", f"runway {value.get('runway')}, {value.get('capacity_effect')}")
    except TimeoutError as error:
        report.fail("NOTAM parsed from notam.raw.v1", str(error))


def ready_plan(gateway: Http, token: Token) -> tuple[str, dict[str, Any]] | None:
    """The first OPTIONS_READY scenario with a plan that changes the roster, and its best such plan. A plan with
    no changes ("every crew stays legal") is a valid answer but leaves nothing for roster-service to apply."""
    status, body = gateway.call("GET", "/api/v1/scenarios?limit=50", token)
    if status != 200 or not isinstance(body, list):
        return None
    for scenario in body:
        if scenario.get("status") != "OPTIONS_READY":
            continue
        sid = str(scenario["scenario_id"])
        status, detail = gateway.call("GET", f"/api/v1/scenarios/{urllib.parse.quote(sid)}", token)
        options = (detail or {}).get("options", []) if status == 200 and isinstance(detail, dict) else []
        changing = sorted((o for o in options if o.get("changes")), key=lambda o: o.get("rank", 99))
        if changing:
            return sid, changing[0]
    return None


def open_scenario(gateway: Http, scheduler: Token, board: dict[str, Any]) -> None:
    items = board.get("items") or []
    if not items:
        return
    cluster = items[0]["cluster_id"]
    risks = [i for i in items if i["cluster_id"] == cluster]
    body = {
        "cluster_id": cluster,
        "crew_ids": sorted({r["crew_id"] for r in risks}),
        "risk_ids": [r["risk_id"] for r in risks],
    }
    status, _ = gateway.call("POST", "/api/v1/scenarios", scheduler, body)
    print(f"      opened a scenario for {cluster}: {status}", flush=True)


def approve(gateway: Http, controller: Token, scenario_id: str, option: dict[str, Any], report: Report) -> None:
    key = f"e2e-{uuid.uuid4()}"
    path = f"/api/v1/scenarios/{urllib.parse.quote(scenario_id)}/approve"
    body = {"option_id": option["option_id"]}
    status, result = gateway.call("POST", path, controller, body, {"Idempotency-Key": key})
    if status == 409 and isinstance(result, dict) and result.get("resolve_required"):
        gateway.call("POST", f"/api/v1/scenarios/{urllib.parse.quote(scenario_id)}/resolve", controller)
        report.fail("approval applied", "roster version moved (409); re-solve requested")
        return
    if status == 200 and isinstance(result, dict) and result.get("outcome") == "APPLIED":
        report.ok(
            "approval applied by controller-1", f"{option['option_id']}, roster version {result.get('roster_version')}"
        )
    else:
        report.fail("approval applied", f"{status} {str(result)[:300]}")
        return
    again_status, again = gateway.call("POST", path, controller, body, {"Idempotency-Key": key})
    replayed = (
        again_status == 200
        and isinstance(again, dict)
        and again.get("replayed") is True
        and again.get("decision_id") == result.get("decision_id")
    )
    (report.ok if replayed else report.fail)("repeated approval replays the first decision", f"{again_status}")
    try:
        changed = wait_for(
            "roster.changed.v1 for the option",
            lambda: topic_find("roster.changed.v1", lambda v: v.get("option_id") == option["option_id"]),
            timeout=120,
        )
        value = changed[0]["value"]
        report.ok(
            "roster change on roster.changed.v1",
            f"version {value.get('roster_version')}, crews {value.get('crew_ids')}",
        )
    except TimeoutError as error:
        report.fail("roster change on roster.changed.v1", str(error))
    check_roster_tables(option, result, report)


def check_roster_tables(option: dict[str, Any], result: dict[str, Any], report: Report) -> None:
    """The option is recorded in roster-service's schema and its seat changes are the current assignments."""
    option_id = str(option["option_id"])
    if not SAFE_ID.match(option_id):
        report.fail("roster change applied in roster-service", f"unexpected option id {option_id!r}")
        return
    applied = psql(f"SELECT roster_version FROM roster.applied_option WHERE option_id = '{option_id}'")
    version = psql("SELECT version FROM roster.roster_state WHERE id = 1")
    problems = []
    if not applied or str(applied[0][0]) != str(result.get("roster_version")):
        problems.append(f"applied_option {applied}")
    if not version or str(version[0][0]) != str(result.get("roster_version")):
        problems.append(f"roster_state {version}")
    seats = []
    for change in option.get("changes", []):
        kind, pairing = change.get("type"), change.get("pairing_id")
        if kind not in ("RESERVE", "SWAP") or not SAFE_ID.match(str(pairing)):
            continue
        rows = psql(f"SELECT crew_id FROM roster.assignment WHERE pairing_id = '{pairing}' AND valid_to IS NULL")
        crews = {r[0] for r in rows}
        # RESERVE: the reserve (other_crew_id) takes crew_id's seat; SWAP: other_crew_id comes in, crew_id goes out.
        incoming, outgoing = change.get("other_crew_id"), change.get("crew_id")
        seats.append(f"{pairing}: {sorted(crews)}")
        if incoming not in crews or outgoing in crews:
            problems.append(f"{kind} on {pairing}: current crews {sorted(crews)}")
    if problems:
        report.fail("roster change applied in roster-service", "; ".join(problems))
    else:
        detail = f"version {version[0][0]}" + (f", {'; '.join(seats)}" if seats else "")
        report.ok("roster change applied in roster-service", detail)


def summary(report: Report) -> int:
    print(f"\n{len(report.passed)} passed, {len(report.failed)} failed", flush=True)
    for line in report.failed:
        print(f"  - {line}", flush=True)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
