#!/usr/bin/env python3
"""Checks the logging and alerting pieces of the Docker Compose stack, end to end.

With at least otel-collector, loki, prometheus, alertmanager, mailpit, alert-webhook and grafana running
(deploy/compose), this script
  1. waits until each of them answers its health endpoint,
  2. sends one log line over OTLP/HTTP to the collector (with a trace id) and finds it in Loki by text and by
     trace_id, which shows the collector -> Loki /otlp path and the structured metadata,
  3. finds lines that the collector read from Docker's log files (containers labelled crewops.logs=file),
  4. checks that Prometheus loaded its alert rules and found Alertmanager, and that Loki's ruler loaded the
     log alert rules,
  5. posts a test alert to Alertmanager and finds the mail in Mailpit (and the call in the webhook's log),
  6. asks Grafana whether its Loki, Prometheus and Alertmanager data sources answer, and
  7. (unless OBS_SKIP_LOG_ALERT=1) writes a "gate failed" line as ml-pipeline and waits for Loki's ruler to fire
     the ModelGateFailed log alert in Alertmanager (about two minutes; the alert says it came from this check).

Only the Python standard library is used. Settings: COLLECTOR_URL, LOKI_URL, PROMETHEUS_URL, ALERTMANAGER_URL,
MAILPIT_URL, GRAFANA_URL, GRAFANA_PASSWORD, COMPOSE_DIR, OBS_TIMEOUT (seconds, default 180).
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
COLLECTOR = os.environ.get("COLLECTOR_URL", "http://localhost:4318")
COLLECTOR_HEALTH = os.environ.get("COLLECTOR_HEALTH_URL", "http://localhost:13133/")
LOKI = os.environ.get("LOKI_URL", "http://localhost:3100")
PROMETHEUS = os.environ.get("PROMETHEUS_URL", "http://localhost:9090")
ALERTMANAGER = os.environ.get("ALERTMANAGER_URL", "http://localhost:9093")
MAILPIT = os.environ.get("MAILPIT_URL", "http://localhost:8025")
GRAFANA = os.environ.get("GRAFANA_URL", "http://localhost:3000")
GRAFANA_PASSWORD = os.environ.get("GRAFANA_PASSWORD", "dev-only-admin-password")
COMPOSE_DIR = Path(os.environ.get("COMPOSE_DIR", HERE.parent.parent / "deploy" / "compose"))
TIMEOUT = float(os.environ.get("OBS_TIMEOUT", "180"))

failures: list[str] = []


def ok(name: str, detail: str = "") -> None:
    print(f"PASS  {name}{f' ({detail})' if detail else ''}", flush=True)


def fail(name: str, detail: str) -> None:
    failures.append(f"{name}: {detail}")
    print(f"FAIL  {name}: {detail}", flush=True)


def call(method: str, url: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    sent = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        sent["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=sent)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        raw, status = error.read(), error.code
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return 0, str(error)
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw.decode(errors="replace")


def wait(what: str, check: Any, timeout: float = TIMEOUT, every: float = 3) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
        except Exception as error:  # noqa: BLE001 - keep polling through start-up errors
            result = None
            print(f"      {what}: {error}", flush=True)
        if result:
            return result
        time.sleep(every)
    raise TimeoutError(f"{what}: nothing within {int(timeout)} s")


def loki_query(query: str, minutes: int = 15) -> list[dict[str, Any]]:
    now = time.time_ns()
    params = urllib.parse.urlencode(
        {
            "query": query,
            "start": now - minutes * 60 * 10**9,
            "end": now + 60 * 10**9,
            "limit": 50,
            "direction": "backward",
        }
    )
    status, body = call("GET", f"{LOKI}/loki/api/v1/query_range?{params}")
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"Loki answered {status}: {str(body)[:200]}")
    return list(body["data"]["result"])


def main() -> int:
    marker = f"obs-check-{secrets.token_hex(6)}"
    trace_id = secrets.token_hex(16)

    # 1. Health
    for name, url, expect in (
        ("otel-collector", COLLECTOR_HEALTH, None),
        ("loki", f"{LOKI}/ready", "ready"),
        ("prometheus", f"{PROMETHEUS}/-/ready", None),
        ("alertmanager", f"{ALERTMANAGER}/-/ready", None),
        ("mailpit", f"{MAILPIT}/readyz", None),
        ("grafana", f"{GRAFANA}/api/health", None),
    ):

        def healthy(url: str = url, expect: str | None = expect) -> bool:
            status, body = call("GET", url)
            return status == 200 and (expect is None or expect in str(body).lower())

        try:
            wait(f"{name} healthy", healthy)
            ok(f"{name} is healthy")
        except TimeoutError as error:
            fail(f"{name} is healthy", str(error))
    if failures:
        return summary()

    # 2. One OTLP log line through the collector into Loki
    now_ns = str(time.time_ns())
    otlp = {
        "resourceLogs": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "observability-check"}}]},
                "scopeLogs": [
                    {
                        "scope": {"name": "observability_check"},
                        "logRecords": [
                            {
                                "timeUnixNano": now_ns,
                                "observedTimeUnixNano": now_ns,
                                "severityNumber": 17,
                                "severityText": "ERROR",
                                "body": {"stringValue": f"{marker} test line from observability_check.py"},
                                "traceId": trace_id,
                                "spanId": secrets.token_hex(8),
                                "attributes": [
                                    {"key": "check.marker", "value": {"stringValue": marker}},
                                    {"key": "user.email", "value": {"stringValue": "someone@example.com"}},
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
    status, body = call("POST", f"{COLLECTOR}/v1/logs", otlp)
    if status == 200:
        ok("collector accepted an OTLP log line", marker)
    else:
        fail("collector accepted an OTLP log line", f"{status} {str(body)[:200]}")
        return summary()
    try:
        streams = wait(
            "the log line in Loki", lambda: loki_query(f'{{service_name="observability-check"}} |= "{marker}"')
        )
        labels = streams[0].get("stream", {})
        ok("Loki finds the line by its text", f"labels: {sorted(labels)[:8]}")
        if labels.get("user_email") or labels.get("user.email"):
            fail("the collector drops personal attributes", "user.email reached Loki")
        else:
            ok("the collector drops personal attributes", "user.email removed")
        by_trace = loki_query(f'{{service_name="observability-check"}} | trace_id="{trace_id}"')
        (ok if by_trace else fail)("Loki finds the line by trace_id (structured metadata)", trace_id)
    except (TimeoutError, RuntimeError) as error:
        fail("Loki finds the line", str(error))

    # 3. Lines read from Docker's log files
    try:
        streams = wait(
            "file-read container logs in Loki",
            lambda: loki_query('{service_name=~"grafana|prometheus|alertmanager|mailpit|alert-webhook|jaeger"}'),
            timeout=min(TIMEOUT, 120),
        )
        names = sorted({s["stream"].get("service_name", "?") for s in streams})
        ok("container logs read from Docker's files reach Loki", ", ".join(names))
    except (TimeoutError, RuntimeError) as error:
        fail("container logs read from Docker's files reach Loki", str(error))

    # 4. Rules and wiring
    status, body = call("GET", f"{PROMETHEUS}/api/v1/rules")
    rules = (
        [r["name"] for g in (body or {}).get("data", {}).get("groups", []) for r in g["rules"]] if status == 200 else []
    )
    (ok if len(rules) >= 8 else fail)("Prometheus loaded the alert rules", f"{len(rules)} rules")
    try:
        wait(
            "Prometheus sees Alertmanager",
            lambda: call("GET", f"{PROMETHEUS}/api/v1/alertmanagers")[1]["data"]["activeAlertmanagers"],
            timeout=60,
        )
        ok("Prometheus sends alerts to Alertmanager")
    except TimeoutError as error:
        fail("Prometheus sends alerts to Alertmanager", str(error))
    status, body = call("GET", f"{LOKI}/prometheus/api/v1/rules")
    log_rules = (
        [r["name"] for g in (body or {}).get("data", {}).get("groups", []) for r in g["rules"]] if status == 200 else []
    )
    (ok if "ModelGateFailed" in log_rules else fail)("Loki's ruler loaded the log alert rules", ", ".join(log_rules))

    # 5. A test alert through Alertmanager to Mailpit and the webhook
    alert = [
        {
            # A new label value each run makes a new alert, so Alertmanager notifies again within group_interval.
            "labels": {
                "alertname": "ObservabilityCheck",
                "severity": "page",
                "service": "observability-check",
                "check_id": marker,
            },
            "annotations": {"summary": f"{marker} test alert from observability_check.py"},
            "startsAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "endsAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 300)),
        }
    ]
    status, body = call("POST", f"{ALERTMANAGER}/api/v2/alerts", alert)
    if status == 200:
        ok("Alertmanager accepted a test alert")
    else:
        fail("Alertmanager accepted a test alert", f"{status} {str(body)[:200]}")

    def mail() -> Any:
        status, body = call("GET", f"{MAILPIT}/api/v1/search?" + urllib.parse.urlencode({"query": marker}))
        return body.get("messages") if status == 200 and isinstance(body, dict) else None

    try:
        messages = wait("the alert mail in Mailpit", mail, timeout=120)
        first = messages[0]
        to = ", ".join(a.get("Address", "") for a in first.get("To", []))
        ok("the alert arrived in Mailpit", f"subject {first.get('Subject', '')[:70]!r} to {to}")
    except TimeoutError as error:
        fail("the alert arrived in Mailpit", str(error))

    def webhook() -> bool:
        result = subprocess.run(
            ["docker", "compose", "logs", "--no-color", "alert-webhook"],
            cwd=COMPOSE_DIR,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return marker in result.stdout

    try:
        wait("the alert at the placeholder webhook", webhook, timeout=60)
        ok("the page alert reached the placeholder webhook")
    except TimeoutError as error:
        fail("the page alert reached the placeholder webhook", str(error))

    # 6. Grafana's data sources
    auth = "Basic " + base64.b64encode(f"admin:{GRAFANA_PASSWORD}".encode()).decode()
    for uid in ("prometheus", "loki"):
        status, body = call("GET", f"{GRAFANA}/api/datasources/uid/{uid}/health", headers={"Authorization": auth})
        healthy = status == 200 and isinstance(body, dict) and str(body.get("status", "")).upper() == "OK"
        (ok if healthy else fail)(f"Grafana's {uid} data source answers", str(body)[:120] if not healthy else "")
    # The Alertmanager data source has no health API; ask Alertmanager through Grafana's proxy instead.
    status, body = call(
        "GET", f"{GRAFANA}/api/datasources/proxy/uid/alertmanager/api/v2/status", headers={"Authorization": auth}
    )
    healthy = status == 200 and isinstance(body, dict) and "cluster" in body
    (ok if healthy else fail)(
        "Grafana's alertmanager data source answers", "" if healthy else f"{status} {str(body)[:120]}"
    )

    # 7. A log alert: Loki's ruler turns a log line into an alert in Alertmanager
    if os.environ.get("OBS_SKIP_LOG_ALERT") != "1":
        now_ns = str(time.time_ns())
        line = {
            "resourceLogs": [
                {
                    "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "ml-pipeline"}}]},
                    "scopeLogs": [
                        {
                            "logRecords": [
                                {
                                    "timeUnixNano": now_ns,
                                    "severityText": "WARN",
                                    "body": {
                                        "stringValue": f"winner gnn; gate failed ({marker}: test line, not a real run)"
                                    },
                                }
                            ]
                        }
                    ],
                }
            ]
        }
        call("POST", f"{COLLECTOR}/v1/logs", line)

        def log_alert() -> bool:
            status, body = call("GET", f"{ALERTMANAGER}/api/v2/alerts?filter=alertname%3D%22ModelGateFailed%22")
            return status == 200 and bool(body)

        try:
            wait("ModelGateFailed in Alertmanager", log_alert, timeout=240, every=10)
            ok("a log line became an alert (Loki ruler -> Alertmanager)", "ModelGateFailed")
        except TimeoutError as error:
            fail("a log line became an alert (Loki ruler -> Alertmanager)", str(error))

    return summary()


def summary() -> int:
    print(f"\n{'all checks passed' if not failures else f'{len(failures)} failed'}", flush=True)
    for line in failures:
        print(f"  - {line}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
