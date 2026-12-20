# Author: Animesh Kumar Dubey
"""End-to-end check of the running Docker Compose stack. Uses only the standard library.

It sends payouts through the Java API and checks what every part did: the bandit served
by ONNX Runtime, idempotency, the cascade, compliance, Kafka events reaching the outcome
worker and Feast, Keycloak sign-in for the operator API, the review queue, signed
webhooks, the kill switch, traces in Jaeger and metrics in Prometheus.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer


def call(method: str, url: str, body: dict | None = None, headers: dict | None = None, form=None):
    data = None
    if body is not None:
        data = json.dumps(body).encode()
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if form is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw or b"null")
        except ValueError:
            return err.code, raw.decode(errors="replace")


def check(condition: bool, message: str) -> None:
    if not condition:
        print(f"FAILED: {message}", file=sys.stderr)
        sys.exit(1)
    print(f"ok: {message}")


def wait_for(fn, what: str, seconds: int = 60):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(2)
    check(False, what)


def wait_for_quietly(fn, seconds: int) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(3)
    return False


class Hooks(BaseHTTPRequestHandler):
    received: list[tuple[str, str]] = []

    def do_POST(self):  # noqa: N802 - http.server naming
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        Hooks.received.append((self.headers.get("X-Corridor-Signature", ""), body))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def payout(api, key, account, amount=2500, name="Asha Rao", callback=None):
    body = {
        "amount": amount,
        "sourceCurrency": "INR",
        "targetCurrency": "EUR",
        "purpose": "FAMILY",
        "beneficiaryName": name,
        "beneficiaryAccount": account,
    }
    if callback:
        body["callbackUrl"] = callback
    headers = {"X-Api-Key": key, "Idempotency-Key": f"e2e-{uuid.uuid4()}"}
    return call("POST", f"{api}/api/v1/payouts", body, headers), body, headers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8080")
    parser.add_argument("--policy", default="http://localhost:8000")
    parser.add_argument("--features", default="http://localhost:6566")
    parser.add_argument("--keycloak", default="http://localhost:8081")
    parser.add_argument("--jaeger", default="http://localhost:16686")
    parser.add_argument("--prometheus", default="http://localhost:9090")
    parser.add_argument("--key", default="local-demo-key")
    parser.add_argument("--webhook-secret", default="local-webhook-secret")
    parser.add_argument("--hook-host", default="host.docker.internal")
    args = parser.parse_args()

    status, info = call("GET", f"{args.policy}/v1/policy")
    check(status == 200 and info["mode"] == "bandit", "route policy serves the trained bandit")
    check(info["backend"] == "onnx", "the network runs on ONNX Runtime")
    check(info["health_source"] == "feast", "route health is read from Feast")
    check(info["report"]["promote"] is True, "the shipped model passed the off-policy gate")
    check(info["fx_forecaster"].startswith("fx-"), "the scikit-learn FX forecaster is loaded")
    status, _ = call("GET", f"{args.policy}/v1/admin/rollout")
    check(status == 401, "the route policy's admin API needs its token")

    status, _ = call("GET", f"{args.api}/api/v1/routes?corridor=INR-EUR&amount=500")
    check(status == 401, "the payout API refuses a request without an API key")

    server = HTTPServer(("0.0.0.0", 9099), Hooks)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    callback = f"http://{args.hook_host}:9099/hooks"
    (status, created), body, headers = payout(
        args.api, args.key, "DE89370400440532013000", callback=callback
    )
    check(status == 201, f"payout created ({created.get('status')})")
    decision = created["decisions"][0]
    check(decision["policyVersion"].startswith("bandit-"), "the bandit chose the route")
    probs = json.loads(decision["propensities"])
    check(abs(sum(probs.values()) - 1) < 1e-6, "propensities sum to one")
    status, replay = call("POST", f"{args.api}/api/v1/payouts", body, headers)
    check(status == 200 and replay["id"] == created["id"], "a replay returns the same payout")

    hook = wait_for(lambda: Hooks.received, "a signed webhook arrived", 40)[0]
    signature, raw = hook
    stamp = signature.split(",")[0][2:]
    expected = hmac.new(args.webhook_secret.encode(), f"{stamp}.{raw}".encode(), hashlib.sha256)
    check(signature.endswith("v1=" + expected.hexdigest()), "the webhook signature verifies")
    check(created["id"] in raw and "Asha" not in raw, "the webhook carries status, not names")

    (status, soft), _, _ = payout(args.api, args.key, "TEST-SOFT-FIRST-42")
    check(soft["attempts"][0]["status"] == "SOFT_FAILED", "the first attempt soft-failed")
    check(len(soft["attempts"]) >= 2, "the orchestrator cascaded to another route")
    first, second = soft["decisions"][0]["chosenRoute"], soft["decisions"][1]["chosenRoute"]
    check(first != second, "the cascade did not retry the same route")

    (status, rejected), _, _ = payout(args.api, args.key, "ACC1", name="Blocked Test Person")
    check(rejected["status"] == "REJECTED", "compliance rejected a sanctioned test name")

    def shared_health():
        st, data = call(
            "POST",
            f"{args.features}/get-online-features",
            {"features": ["route_health:observations"], "entities": {"route_id": [first]}},
        )
        values = data["results"][1]["values"] if st == 200 else [None]
        return values[0]

    count = wait_for(shared_health, "Kafka events reached the worker and Feast", 60)
    check(count >= 1, f"Feast holds health for {first} ({count} outcomes)")

    status, token = call(
        "POST",
        f"{args.keycloak}/realms/corridor/protocol/openid-connect/token",
        form={
            "grant_type": "password",
            "client_id": "corridor-ops-cli",
            "username": "ops-demo",
            "password": "local-demo-only",
        },
    )
    check(status == 200, "the operator signed in with Keycloak")
    bearer = {"Authorization": f"Bearer {token['access_token']}"}
    status, _ = call("GET", f"{args.api}/api/v1/admin/reason-reviews")
    check(status == 401, "the operator API needs a Keycloak token")
    status, reviews = call("GET", f"{args.api}/api/v1/admin/reason-reviews", headers=bearer)
    check(
        status == 200 and isinstance(reviews, list),
        f"the review queue answers ({len(reviews)} open)",
    )
    status, viewer = call(
        "POST",
        f"{args.keycloak}/realms/corridor/protocol/openid-connect/token",
        form={
            "grant_type": "password",
            "client_id": "corridor-ops-cli",
            "username": "viewer-demo",
            "password": "local-demo-only",
        },
    )
    status, _ = call(
        "GET",
        f"{args.api}/api/v1/admin/reason-reviews",
        headers={"Authorization": f"Bearer {viewer['access_token']}"},
    )
    check(status == 403, "a viewer cannot use the operator API")

    status, killed = call(
        "POST", f"{args.api}/api/v1/admin/routing/kill-switch?enabled=true", headers=bearer
    )
    check(status == 200 and killed["kill_switch"] is True, "the operator turned on the kill switch")
    (status, ruled), _, _ = payout(args.api, args.key, "DE89370400440532013000")
    check(ruled["decisions"][0]["mode"] == "kill-switch", "the kill switch routes by the rule")
    call("POST", f"{args.api}/api/v1/admin/routing/kill-switch?enabled=false", headers=bearer)

    seen = {"services": ""}

    def traced():
        # Jaeger v2 answers on /api/v3/services ({"services": [...]}) and on the older
        # /api/services ({"data": [...]}); read both as text, as the services list is all we need.
        text = ""
        for path in ("/api/v3/services", "/api/services"):
            st, data = call("GET", f"{args.jaeger}{path}")
            text += json.dumps(data) if st == 200 else ""
        seen["services"] = text
        return "corridor-payout-api" in text and "corridor-route-policy" in text

    if not wait_for_quietly(traced, 120):
        check(False, f"traces from both services reached Jaeger (saw {seen['services'][:300]})")
    check(True, "traces from both services reached Jaeger")

    def scraped():
        st, data = call(
            "GET",
            f"{args.prometheus}/api/v1/query?query=sum(corridor_route_decisions_total)",
        )
        return st == 200 and data["data"]["result"]

    wait_for(scraped, "Prometheus scraped the routing metrics", 60)
    check(True, "Prometheus scraped the routing metrics")
    server.shutdown()
    print("All end-to-end checks passed.")


if __name__ == "__main__":
    main()
