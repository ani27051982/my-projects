#!/usr/bin/env python3
"""Failure tests on the whole Docker Compose stack: cut one dependency at a time and check that CrewOps degrades
the way the design says, then restore it and check that it recovers.

Start the stack with the chaos profile first (Toxiproxy between the services and their stores):

    cd deploy/compose
    export COMPOSE_ENV_FILES=.env,chaos.env      # every docker compose call reads chaos.env after .env
    docker compose up -d --build --wait
    python3 ../../tests/chaos/run_chaos.py

Each scenario disables one Toxiproxy proxy through its HTTP API (http://localhost:8474), checks the degraded
behaviour, enables the proxy again and checks recovery:

  redis     the risk board still answers 200 and is marked stale; fresh again after the restore
  postgres  the gateway answers 503 DEGRADED for the ops API and its crew-ops-api breaker opens
            (/actuator/circuitbreakers); the breaker closes and calls succeed after the restore
  kafka     an approval (or, with no scenario ready, a new recovery request) is still accepted while Redpanda is
            away, because it goes through the outbox; its event reaches Kafka after the restore
  llm       a NOTAM is routed to the review queue instead of being dropped, and notam-service reports DEGRADED on
            /health/breakers; NOTAMs are accepted again after the restore
  mongo     notam-service keeps answering its health checks, and NOTAM reads come back after the restore

Only the Python standard library is used, and the HTTP helpers of tests/e2e/replay_day.py. Settings:
GATEWAY_URL, KEYCLOAK_URL, TOXIPROXY_URL, CREWOPS_DEV_PASSWORD, COMPOSE_DIR, CHAOS_ONLY (comma-separated scenario
names), CHAOS_REPLAY=1 (seed the roster and replay a day first, so the Kafka scenario can approve a real plan),
CHAOS_REPORT (JSON report path, default chaos-report.json). Exit code 0 when every check passed.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import time
import urllib.parse
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "e2e"))

from replay_day import Http, Report, compose, token_for, topic_messages  # noqa: E402

# Every docker compose call below (and in replay_day) must see the chaos settings, or Compose would recreate the
# services with their direct addresses when a one-shot job starts.
os.environ.setdefault("COMPOSE_ENV_FILES", ".env,chaos.env")

GATEWAY = os.environ.get("GATEWAY_URL", "http://localhost:8080").rstrip("/")
TOXIPROXY = os.environ.get("TOXIPROXY_URL", "http://localhost:8474").rstrip("/")
REPORT_PATH = Path(os.environ.get("CHAOS_REPORT", "chaos-report.json"))
ONLY = {s.strip() for s in os.environ.get("CHAOS_ONLY", "").split(",") if s.strip()}
PROXIES = ("postgres", "redpanda", "redis", "mongo", "llm")

NOTAM = """{nid} NOTAMN
Q) KZNY/QMRLC/IV/NBO/A/000/999/4038N07347W005
A) KJFK B) 2612231400 C) 2612232000
E) RWY 22R/04L CLSD DUE TO MAINT {tag}"""


def poll(what: str, check: Callable[[], Any], timeout: float = 90, every: float = 2) -> Any:
    """Calls check until it returns something truthy; raises TimeoutError with the last value otherwise."""
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        try:
            last = check()
        except Exception as error:  # noqa: BLE001 - keep polling through the failure we caused on purpose
            last = f"{type(error).__name__}: {error}"
        if last and not isinstance(last, str):
            return last
        time.sleep(every)
    raise TimeoutError(f"{what}: not seen within {int(timeout)} s (last: {str(last)[:200]})")


class Toxiproxy:
    def __init__(self, base: str) -> None:
        self.http = Http(base)

    def proxies(self) -> dict[str, Any]:
        status, body = self.http.call("GET", "/proxies")
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"Toxiproxy answered {status}: {body}")
        return body

    def set_enabled(self, name: str, enabled: bool) -> None:
        status, body = self.http.call("POST", f"/proxies/{name}", body={"enabled": enabled})
        if status not in (200, 201):
            raise RuntimeError(f"could not {'enable' if enabled else 'disable'} {name}: {status} {body}")

    def add_latency(self, name: str, ms: int) -> None:
        toxic = {"name": f"{name}-latency", "type": "latency", "stream": "downstream", "attributes": {"latency": ms}}
        status, body = self.http.call("POST", f"/proxies/{name}/toxics", body=toxic)
        if status not in (200, 201):
            raise RuntimeError(f"could not slow {name}: {status} {body}")

    def reset(self) -> None:
        """Enables every proxy and removes every toxic."""
        self.http.call("POST", "/reset")


class Chaos:
    def __init__(self) -> None:
        self.report = Report()
        self.results: list[dict[str, Any]] = []
        self.gateway = Http(GATEWAY)
        self.toxi = Toxiproxy(TOXIPROXY)
        self.dispatcher = ""
        self.scheduler = ""

    # ---- helpers ---------------------------------------------------------------------------------
    def check(self, scenario: str, name: str, passed: bool, detail: str = "") -> bool:
        (self.report.ok if passed else self.report.fail)(f"[{scenario}] {name}", detail or ("" if passed else "failed"))
        self.results.append({"scenario": scenario, "check": name, "passed": passed, "detail": detail})
        return passed

    def expect(self, scenario: str, name: str, what: Callable[[], Any], timeout: float = 90) -> Any:
        try:
            value = poll(name, what, timeout=timeout)
            self.check(scenario, name, True, str(value)[:160] if not isinstance(value, bool) else "")
            return value
        except TimeoutError as error:
            self.check(scenario, name, False, str(error))
            return None

    def risks(self) -> tuple[int, Any]:
        return self.gateway.call("GET", "/api/v1/risks", self.dispatcher)

    def gateway_breaker(self, name: str) -> str:
        """The gateway's breaker state from /actuator/circuitbreakers, or from its Prometheus metrics."""
        status, body = self.gateway.call("GET", "/actuator/circuitbreakers", self.dispatcher)
        if status == 200 and isinstance(body, dict):
            state = (body.get("circuitBreakers") or {}).get(name, {}).get("state")
            if state:
                return str(state)
        status, text = self.gateway.call("GET", "/actuator/prometheus", headers={"Accept": "text/plain"})
        for line in str(text).splitlines():
            if line.startswith("resilience4j_circuitbreaker_state") and f'name="{name}"' in line:
                if line.rstrip().endswith(" 1.0") or line.rstrip().endswith(" 1"):
                    return line.split('state="', 1)[1].split('"', 1)[0].upper()
        return "UNKNOWN"

    def service_breakers(self, service: str, port: int) -> dict[str, Any]:
        """A Python service's /health/breakers, read inside its container (the port is not published)."""
        code = (
            "import json, urllib.request; "
            f"print(urllib.request.urlopen('http://127.0.0.1:{port}/health/breakers', timeout=5).read().decode())"
        )
        result = compose("exec", "-T", service, "python", "-c", code, check=False, timeout=60)
        return json.loads(result.stdout) if result.returncode == 0 and result.stdout.strip() else {}

    def parse_notam(self, tag: str) -> tuple[int, Any]:
        nid = f"Z{uuid.uuid4().int % 10000:04d}/26"
        return self.gateway.call(
            "POST",
            "/notams/parse",
            self.dispatcher,
            {"notam_id": nid, "station": "KJFK", "text": NOTAM.format(nid=nid, tag=f"{tag}-{uuid.uuid4().hex[:6]}")},
        )

    def seed_board(self) -> None:
        """Makes sure Redis holds a risk board, so that "fresh" and "stale" can be told apart without a replay."""
        latest = compose("exec", "-T", "redis", "redis-cli", "GET", "risk:latest", check=False).stdout.strip()
        run_id = latest.strip('"') if latest else ""
        has_board = run_id and compose(
            "exec", "-T", "redis", "redis-cli", "EXISTS", f"risk:board:{run_id}", check=False
        ).stdout.strip().endswith("1")
        if has_board:
            return
        board = {
            "run_id": "chaos-seed",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "threshold": 0.3,
            "items": [],
        }
        compose("exec", "-T", "redis", "redis-cli", "SET", "risk:board:chaos-seed", json.dumps(board))
        compose("exec", "-T", "redis", "redis-cli", "SET", "risk:latest", "chaos-seed")
        print("      seeded an empty risk board (run chaos-seed) in Redis", flush=True)

    # ---- set-up ------------------------------------------------------------------------------------
    def setup(self) -> bool:
        try:
            poll("ready gateway", lambda: self.gateway.call("GET", "/actuator/health/readiness")[0] == 200, 300)
            listed = self.toxi.proxies()
            missing = [p for p in PROXIES if p not in listed]
            if not self.check(
                "setup", "Toxiproxy has every proxy", not missing, f"missing: {missing}" if missing else ""
            ):
                return False
            self.toxi.reset()
            self.dispatcher, self.scheduler = token_for("dispatcher-1"), token_for("scheduler-1")
            self.check("setup", "Keycloak signs in dispatcher-1 and scheduler-1", True)
        except Exception as error:  # noqa: BLE001
            self.check("setup", "stack, Toxiproxy and sign-in", False, str(error))
            return False
        if os.environ.get("CHAOS_REPLAY") == "1":
            # The solver plans against the simulated roster, so roster-service has to hold the same one (as in the
            # end-to-end run); otherwise an approval names crews and pairings it does not know and it answers 400.
            seeded = compose("exec", "-T", "ingest-service", "crewops", "roster", "seed", check=False)
            last = (seeded.stdout.strip().splitlines() or [""])[-1]
            self.check(
                "setup",
                "roster-service seeded with the simulated roster",
                seeded.returncode == 0 and '"seeded"' in last,
                last[:160] if seeded.returncode == 0 else (seeded.stderr or seeded.stdout)[-200:],
            )
            result = compose("--profile", "replay", "run", "--rm", "replay-day", check=False)
            self.check("setup", "replay started", result.returncode == 0, (result.stderr or result.stdout)[-200:])
        self.seed_board()
        self.expect("setup", "risk board answers and is fresh", lambda: self.fresh_board())
        status, body = self.parse_notam("baseline")
        accepted = status == 200 and isinstance(body, dict) and body.get("status") == "ACCEPTED"
        self.check("setup", "a NOTAM is read through the LLM proxy", accepted, f"{status} {str(body)[:160]}")
        return True

    def fresh_board(self) -> Any:
        status, body = self.risks()
        return body if status == 200 and isinstance(body, dict) and body.get("stale") is False else None

    # ---- scenarios -------------------------------------------------------------------------------
    def scenario_redis(self) -> None:
        name = "redis"
        self.toxi.set_enabled("redis", False)
        try:

            def stale() -> Any:
                status, body = self.risks()
                return body if status == 200 and isinstance(body, dict) and body.get("stale") is True else None

            self.expect(name, "risk board still answers 200 and is marked stale", stale, 60)
            status, _ = self.gateway.call("GET", "/actuator/health/readiness")
            self.check(name, "gateway stays ready (its rate limiter fails open)", status == 200, f"{status}")
        finally:
            self.toxi.set_enabled("redis", True)
        self.expect(name, "risk board is fresh again after the restore", self.fresh_board, 90)

    def scenario_postgres(self) -> None:
        name = "postgres"
        self.toxi.set_enabled("postgres", False)
        try:

            def degraded() -> Any:
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                    answers = list(
                        pool.map(
                            lambda _: self.gateway.call("GET", "/api/v1/scenarios?limit=5", self.dispatcher), range(6)
                        )
                    )
                hits = [b for s, b in answers if s == 503 and isinstance(b, dict) and b.get("status") == "DEGRADED"]
                return hits[0] if hits else None

            body = self.expect(name, "gateway answers 503 DEGRADED for the ops API", degraded, 90)
            if isinstance(body, dict):
                self.check(name, "the 503 says why", bool(body.get("reason")), f"reason {body.get('reason')}")

            def breaker_open() -> Any:
                degraded()  # keep calls flowing so the breaker sees failures
                state = self.gateway_breaker("crew-ops-api")
                return {"state": state} if state in ("OPEN", "FORCED_OPEN") else None

            self.expect(name, "gateway breaker crew-ops-api is OPEN (/actuator/circuitbreakers)", breaker_open, 90)
        finally:
            self.toxi.set_enabled("postgres", True)

        def scenarios_ok() -> Any:
            status, body = self.gateway.call("GET", "/api/v1/scenarios?limit=5", self.dispatcher)
            return status == 200

        self.expect(name, "ops API answers 200 again after the restore", scenarios_ok, 120)

        def breaker_closed() -> Any:
            self.gateway.call("GET", "/api/v1/scenarios?limit=5", self.dispatcher)
            state = self.gateway_breaker("crew-ops-api")
            return {"state": state} if state == "CLOSED" else None

        self.expect(name, "gateway breaker crew-ops-api is CLOSED again", breaker_closed, 90)

    def ready_scenario(self) -> dict[str, Any] | None:
        status, body = self.gateway.call("GET", "/api/v1/scenarios?limit=50", self.dispatcher)
        if status != 200 or not isinstance(body, list):
            return None
        for item in body:
            if item.get("status") != "OPTIONS_READY":
                continue
            sid = urllib.parse.quote(str(item["scenario_id"]))
            status, detail = self.gateway.call("GET", f"/api/v1/scenarios/{sid}", self.dispatcher)
            if status == 200 and isinstance(detail, dict) and detail.get("options"):
                # The detail keeps the id inside "scenario"; the list item has it at the top.
                return {**detail, "scenario_id": str(item["scenario_id"])}
        return None

    def scenario_kafka(self) -> None:
        name = "kafka"
        wait_s = 600 if os.environ.get("CHAOS_REPLAY") == "1" else 5
        try:
            ready = poll("scenario with options", self.ready_scenario, timeout=wait_s, every=10)
        except TimeoutError:
            ready = None
        self.toxi.set_enabled("redpanda", False)
        topic, needle = "", ""
        try:
            time.sleep(3)  # let the producers notice
            if ready:
                option = sorted(ready["options"], key=lambda o: o.get("rank", 99))[0]
                sid = str(ready.get("scenario_id"))
                status, body = self.gateway.call(
                    "POST",
                    f"/api/v1/scenarios/{urllib.parse.quote(sid)}/approve",
                    self.dispatcher,
                    {"option_id": option["option_id"]},
                    {"Idempotency-Key": f"chaos-{uuid.uuid4()}"},
                )
                applied = status == 200 and isinstance(body, dict) and body.get("outcome") == "APPLIED"
                moved = status == 409
                self.check(
                    name,
                    "an approval is accepted while Kafka is down (outbox)",
                    applied or moved,
                    f"{status} {str(body)[:160]}" + (" (roster moved; still answered, nothing lost)" if moved else ""),
                )
                topic, needle = "roster.changed.v1", sid if applied else ""
            else:
                cluster = f"chaos-{uuid.uuid4().hex[:8]}"
                status, body = self.gateway.call(
                    "POST",
                    "/api/v1/scenarios",
                    self.scheduler,
                    {"cluster_id": cluster, "crew_ids": ["chaos-crew-1"], "risk_ids": []},
                )
                accepted = status in (200, 201, 202)
                self.check(
                    name,
                    "a recovery request is accepted while Kafka is down (outbox; no ready plan to approve)",
                    accepted,
                    f"{status} {str(body)[:160]}",
                )
                if accepted and isinstance(body, dict):
                    topic, needle = "recovery.requested.v1", str(body.get("scenario_id") or cluster)
            status, _ = self.gateway.call("GET", "/actuator/health/readiness")
            self.check(name, "gateway stays ready", status == 200, f"{status}")
        finally:
            self.toxi.set_enabled("redpanda", True)
        if topic and needle:

            def delivered() -> Any:
                result = compose(
                    "exec",
                    "-T",
                    "redpanda",
                    "rpk",
                    "topic",
                    "consume",
                    topic,
                    "-o",
                    "-20",
                    "-n",
                    "20",
                    "--fetch-max-wait",
                    "2s",
                    check=False,
                    timeout=60,
                )
                return needle in result.stdout

            self.expect(name, f"the outbox delivers the event to {topic} after the restore", delivered, 120)
        else:
            records = topic_messages("roster.changed.v1", 1)
            self.check(name, "Kafka answers again after the restore", isinstance(records, list), "")

    def scenario_llm(self) -> None:
        name = "llm"
        self.toxi.set_enabled("llm", False)
        try:
            outcomes = [self.parse_notam("llm-down") for _ in range(3)]
            reviewed = [b for s, b in outcomes if s == 200 and isinstance(b, dict) and b.get("status") == "REVIEW"]
            self.check(
                name,
                "NOTAMs go to the review queue, not lost",
                len(reviewed) == len(outcomes),
                ", ".join(f"{s} {b.get('status') if isinstance(b, dict) else b}" for s, b in outcomes),
            )
            if reviewed:
                status, queue = self.gateway.call("GET", "/notams/review?status=OPEN&limit=200", self.dispatcher)
                ids = {item.get("notam_id") for item in queue} if status == 200 and isinstance(queue, list) else set()
                self.check(name, "they are listed for review", reviewed[0].get("notam_id") in ids, f"{len(ids)} open")
            report = self.service_breakers("notam-service", 8094)
            self.check(
                name,
                "notam-service reports DEGRADED on /health/breakers",
                report.get("status") == "DEGRADED",
                json.dumps(report)[:200],
            )
        finally:
            self.toxi.set_enabled("llm", True)

        def accepted() -> Any:
            status, body = self.parse_notam("llm-back")
            return body if status == 200 and isinstance(body, dict) and body.get("status") == "ACCEPTED" else None

        self.expect(name, "NOTAMs are accepted again after the restore (breaker closed)", accepted, 120)
        self.expect(
            name,
            "notam-service reports UP on /health/breakers",
            lambda: self.service_breakers("notam-service", 8094).get("status") == "UP",
            60,
        )

    def scenario_mongo(self) -> None:
        name = "mongo"
        self.toxi.set_enabled("mongo", False)
        try:
            time.sleep(3)
            live = compose(
                "exec",
                "-T",
                "notam-service",
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8094/health/live', timeout=5)",
                check=False,
                timeout=60,
            )
            self.check(name, "notam-service stays alive", live.returncode == 0, live.stderr[-160:])
            status, _ = self.gateway.call("GET", "/notams?limit=5", self.dispatcher)
            self.check(name, "a NOTAM read fails cleanly (no hang past the gateway timeout)", status != 0, f"{status}")
        finally:
            self.toxi.set_enabled("mongo", True)

        def reads_back() -> Any:
            status, body = self.gateway.call("GET", "/notams?limit=5", self.dispatcher)
            return status == 200 and isinstance(body, list)

        self.expect(name, "NOTAM reads answer 200 again after the restore", reads_back, 120)

    # ---- run ---------------------------------------------------------------------------------------
    def run(self) -> int:
        started = time.time()
        if self.setup():
            for scenario in ("redis", "postgres", "kafka", "llm", "mongo"):
                if ONLY and scenario not in ONLY:
                    continue
                print(f"\n== {scenario}: cut, check, restore, check", flush=True)
                try:
                    getattr(self, f"scenario_{scenario}")()
                except Exception as error:  # noqa: BLE001 - report and carry on with the next link
                    self.check(scenario, "scenario ran", False, f"{type(error).__name__}: {error}")
                finally:
                    self.toxi.reset()
            self.expect("final", "every proxy enabled and the gateway ready", self.all_back, 120)
        REPORT_PATH.write_text(
            json.dumps(
                {
                    "seconds": round(time.time() - started),
                    "passed": len(self.report.passed),
                    "failed": len(self.report.failed),
                    "checks": self.results,
                },
                indent=2,
            )
        )
        print(f"\n{len(self.report.passed)} passed, {len(self.report.failed)} failed (report: {REPORT_PATH})")
        for line in self.report.failed:
            print(f"  - {line}")
        return 1 if self.report.failed else 0

    def all_back(self) -> Any:
        enabled = all(p.get("enabled") for p in self.toxi.proxies().values())
        return enabled and self.gateway.call("GET", "/actuator/health/readiness")[0] == 200


if __name__ == "__main__":
    sys.exit(Chaos().run())
