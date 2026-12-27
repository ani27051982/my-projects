# Author: Animesh Kumar Dubey
"""End-to-end check of the running Docker Compose platform. Uses only the standard library.

Start it with docker-compose.yml and docker-compose.test.yml. Every payout goes in through the
gateway, as a merchant would send it, and the check then looks at what each part did with it:
partners over mutual TLS, the saga, Kafka, Feast, ClickHouse, webhooks, Keycloak, traces, logs,
metrics and alerts.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter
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


def sign_in(keycloak, **form):
    url = f"{keycloak}/realms/corridor/protocol/openid-connect/token"
    status, token = call("POST", url, form=form)
    check(status == 200, f"{form.get('username') or form['client_id']} signed in with Keycloak")
    return {"Authorization": f"Bearer {token['access_token']}"}


def operator(keycloak, name):
    return sign_in(
        keycloak,
        grant_type="password",
        client_id="corridor-ops-cli",
        username=name,
        password="local-demo-only",
    )


def check_doors(a):
    """Who gets in where."""
    status, answer = call("GET", f"{a.api}/api/v1/routes?corridor=INR-EUR&amount=500")
    check(status == 401 and "Missing" in answer["detail"], "the gateway asks for credentials")
    status, _ = call(
        "GET", f"{a.api}/api/v1/routes?corridor=INR-EUR&amount=500", headers={"X-Api-Key": "wrong"}
    )
    check(status == 401, "the payout API refuses an unknown key")
    check(call("GET", f"{a.api}/actuator/health")[0] == 404, "health and metrics are not public")
    status, _ = call("GET", f"{a.policy}/v1/partners/health")
    check(status == 401, "the route policy answers only services with a token")
    try:
        urllib.request.urlopen(f"{a.partners}/health", timeout=5)
        check(False, "partners refuse a caller without a certificate")
    except (urllib.error.URLError, OSError):
        check(True, "partners refuse a caller without a certificate")
    ops, viewer = operator(a.keycloak, "ops-demo"), operator(a.keycloak, "viewer-demo")
    held = f"{a.api}/api/v1/admin/payouts/held"
    check(call("GET", held, headers={"X-Api-Key": a.key})[0] == 401, "a merchant is no operator")
    check(call("GET", held, headers=viewer)[0] == 403, "a viewer may not use the operator API")
    check(call("GET", held, headers=ops)[0] == 200, "an operator may")
    merchant = sign_in(
        a.keycloak,
        grant_type="client_credentials",
        client_id="merchant-demo",
        client_secret="local-merchant-secret",
    )
    check(
        call("GET", f"{a.api}/api/v1/routes?corridor=INR-EUR&amount=500", headers=merchant)[0]
        == 200,
        "a merchant can sign in with a token instead of a key",
    )
    return ops


def check_model(a):
    status, info = call("GET", f"{a.policy}/v1/policy")
    check(status == 200 and info["mode"] == "bandit", "route policy serves the trained bandit")
    check(info["backend"] == "onnx", "the network runs on ONNX Runtime")
    check(info["health_source"] == "feast", "route health is read from Feast")
    check(info["report"]["promote"] is True, "the shipped model passed the off-policy gate")
    check(info["fx_forecaster"].startswith("fx-"), "the FX forecaster is loaded")


def check_payout(a):
    """One ordinary payout, from the merchant's request to the signed webhook."""
    server = HTTPServer(("0.0.0.0", 9099), Hooks)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    callback = f"http://{a.hook_host}:9099/hooks"
    (status, created), body, headers = payout(a.api, a.key, GOOD_ACCOUNT, callback=callback)
    check(status == 201, f"payout created ({created.get('status')})")
    check(created["amountCurrency"] == "EUR", "the amount is in the currency Asha receives")
    decision = created["decisions"][0]
    check(decision["policyVersion"].startswith("bandit-"), "the bandit chose the route")
    probs = json.loads(decision["propensities"])
    check(abs(sum(probs.values()) - 1) < 1e-5, "propensities sum to one")
    status, replay = call("POST", f"{a.api}/api/v1/payouts", body, headers)
    check(status == 200 and replay["id"] == created["id"], "a replay returns the same payout")
    status, _ = call("POST", f"{a.api}/api/v1/payouts", {**body, "amount": 9}, headers)
    check(status == 409, "the same key with another amount is refused")

    signature, raw = wait_for(lambda: Hooks.received, "a signed webhook arrived", 40)[0]
    stamp = signature.split(",")[0][2:]
    expected = hmac.new(a.webhook_secret.encode(), f"{stamp}.{raw}".encode(), hashlib.sha256)
    check(signature.endswith("v1=" + expected.hexdigest()), "the webhook signature verifies")
    check(created["id"] in raw and "Asha" not in raw, "the webhook carries status, not names")
    server.shutdown()

    (status, rejected), _, _ = payout(a.api, a.key, "ACC1", name="Blocked Test Person")
    check(rejected["status"] == "REJECTED", "compliance rejected a sanctioned test name")
    return created


def check_cascade(a):
    (_, soft), _, _ = payout(a.api, a.key, "TEST-SOFT-FIRST-42")
    check(soft["attempts"][0]["status"] == "SOFT_FAILED", "the first partner was unavailable")
    first, second = (d["chosenRoute"] for d in soft["decisions"][:2])
    check(first != second, "the saga went on to another partner")
    return first


def follow(a, payout_id, wanted, seconds):
    def look():
        _, now = call("GET", f"{a.api}/api/v1/payouts/{payout_id}", headers={"X-Api-Key": a.key})
        return now if now["status"] in wanted else None

    return wait_for(look, f"payout reached {wanted}", seconds)


def check_silence(a, ops):
    """The case this saga exists for: a partner that does not answer."""
    started = time.time()
    (status, silent), _, _ = payout(a.api, a.key, "TEST-SILENT-1")
    check(status == 202, f"no final answer in time: 202 after {time.time() - started:.1f} s")
    done = follow(a, silent["id"], ["COMPLETED"], 90)
    check(len(done["attempts"]) == 1, "the silent partner had paid, and nobody else was asked")

    (_, lost), _, _ = payout(a.api, a.key, "TEST-LOST-1")
    done = follow(a, lost["id"], ["COMPLETED", "FAILED"], 90)
    check(len(done["attempts"]) >= 2, "a lost message was cancelled before the next partner")
    check(done["attempts"][0]["status"] == "SOFT_FAILED", "the lost attempt is closed")

    (_, held), _, _ = payout(a.api, a.key, "TEST-HELD-1")
    if a.wait_for_held:
        follow(a, held["id"], ["HELD"], a.wait_for_held)
        mail = wait_for(lambda: alert_mail(a, "PayoutHeld"), "the PayoutHeld alert was mailed", 90)
        check(bool(mail), "a held payout mails the operators")
        status, _ = call(
            "POST",
            f"{a.api}/api/v1/admin/payouts/{held['id']}/resolve",
            {"outcome": "SETTLED", "reason": "partner confirmed", "partnerReference": "REF-1"},
            headers=ops,
        )
        check(status == 202, "the operator resolved the held payout")
        follow(a, held["id"], ["COMPLETED"], 60)
        check(True, "the saga finished it")
    summary = partner_ledger(a)
    check(
        summary["payouts_paid_twice"] == [], f"nobody was paid twice ({summary['messages']} sent)"
    )


def alert_mail(a, name):
    _, box = call("GET", f"{a.mail}/api/v1/messages?limit=200")
    return [m for m in box["messages"] if name in m["Subject"]]


def partner_ledger(a):
    context = ssl.create_default_context(cafile=f"{a.certs}/ca.pem")
    context.load_cert_chain(f"{a.certs}/payout-api.pem", f"{a.certs}/payout-api.key")
    with urllib.request.urlopen(f"{a.partners}/ledger", context=context, timeout=10) as answer:
        return json.loads(answer.read())


def check_events(a, created, route):
    def shared_health():
        body = {"features": ["route_health:observations"], "entities": {"route_id": [route]}}
        status, data = call("POST", f"{a.features}/get-online-features", body)
        return data["results"][1]["values"][0] if status == 200 else None

    count = wait_for(shared_health, "events reached the worker and Feast", 60)
    check(count >= 1, f"Feast holds health for {route} ({count} outcomes)")

    def clickhouse(query):
        request = urllib.request.Request(a.clickhouse, data=query.encode())
        request.add_header("X-ClickHouse-User", "default")
        request.add_header("X-ClickHouse-Key", "clickhouse-local-only")
        with urllib.request.urlopen(request, timeout=10) as answer:
            return int(answer.read())

    payouts = f"SELECT count() FROM corridor.payouts FINAL WHERE payoutId = '{created['id']}'"
    wait_for(lambda: clickhouse(payouts) == 1, "the payout reached ClickHouse", 60)
    check(True, "the payout reached ClickHouse, once")
    fx = "SELECT count() FROM corridor.fx_observations FINAL"
    wait_for(lambda: clickhouse(fx) > 0, "partner FX quotes reached ClickHouse", 90)
    check(True, "partner FX quotes reached ClickHouse")


def check_operations(a, ops):
    status, reviews = call("GET", f"{a.api}/api/v1/admin/reason-reviews", headers=ops)
    check(status == 200, f"the review queue answers ({len(reviews)} open)")
    switch = f"{a.api}/api/v1/admin/routing/kill-switch"
    status, killed = call("POST", f"{switch}?enabled=true", headers=ops)
    check(status == 200 and killed["kill_switch"] is True, "the operator turned on the kill switch")
    (_, ruled), _, _ = payout(a.api, a.key, GOOD_ACCOUNT)
    check(ruled["decisions"][0]["mode"] == "kill-switch", "the kill switch routes by the rule")
    call("POST", f"{switch}?enabled=false", headers=ops)


def check_limits(a):
    """More requests at once than the burst allows."""
    codes = []

    def one():
        codes.append(payout(a.api, a.key, GOOD_ACCOUNT)[0][0])

    threads = [threading.Thread(target=one) for _ in range(60)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(429 in codes and set(codes) <= {201, 202, 429}, f"a burst is limited: {Counter(codes)}")


def check_telemetry(a, created):
    seen = {"services": ""}

    def traced():
        # Jaeger v2 answers on /api/v3/services ({"services": [...]}) and on the older
        # /api/services ({"data": [...]}); read both as text, as the services list is all we need.
        text = ""
        for path in ("/api/v3/services", "/api/services"):
            status, data = call("GET", f"{a.jaeger}{path}")
            text += json.dumps(data) if status == 200 else ""
        seen["services"] = text
        return all(s in text for s in SERVICES)

    if not wait_for_quietly(traced, 120):
        check(False, f"traces from every service reached Jaeger (saw {seen['services'][:300]})")
    check(True, "traces from gateway, payout API and route policy reached Jaeger")

    def query(expression):
        url = f"{a.prometheus}/api/v1/query?" + urllib.parse.urlencode({"query": expression})
        status, data = call("GET", url)
        return data["data"]["result"] if status == 200 else []

    wait_for(lambda: query("sum(corridor_route_decisions_total)"), "routing metrics", 60)
    wait_for(lambda: len(query("up == 1")) == 4, "Prometheus scrapes all four services", 60)
    check(True, "Prometheus scrapes all four services")

    def logs(selector):
        url = f"{a.loki}/loki/api/v1/query_range?" + urllib.parse.urlencode(
            {"query": selector, "limit": 1000, "since": "1h"}
        )
        status, data = call("GET", url)
        return data["data"]["result"] if status == 200 else []

    names = "|".join(SERVICES)
    wait_for(lambda: logs(f'{{service_name=~"{names}"}}'), "log lines reached Loki", 60)
    check(True, "log lines reached Loki")
    leaked = logs('{service_name=~"corridor-.+"} |~ "Asha|DE8937|TEST-S"')
    check(not leaked, "no names or account numbers in the logs")


GOOD_ACCOUNT = "DE89370400440532013000"
SERVICES = ("corridor-gateway", "corridor-payout-api", "corridor-route-policy")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8088", help="the gateway")
    parser.add_argument("--policy", default="http://localhost:8000")
    parser.add_argument("--features", default="http://localhost:6566")
    parser.add_argument("--partners", default="https://localhost:8090")
    parser.add_argument("--clickhouse", default="http://localhost:8123")
    parser.add_argument("--keycloak", default="http://localhost:8081")
    parser.add_argument("--jaeger", default="http://localhost:16686")
    parser.add_argument("--prometheus", default="http://localhost:9090")
    parser.add_argument("--loki", default="http://localhost:3100")
    parser.add_argument("--mail", default="http://localhost:8025")
    parser.add_argument("--certs", required=True, help="folder with the generated certificates")
    parser.add_argument("--key", default="local-demo-key")
    parser.add_argument("--webhook-secret", default="local-webhook-secret")
    parser.add_argument("--hook-host", default="host.docker.internal")
    parser.add_argument(
        "--wait-for-held",
        type=int,
        default=0,
        help="seconds to wait for a payout to be held; needs short PARTNER_STATUS_CHECKS",
    )
    a = parser.parse_args()

    ops = check_doors(a)
    check_model(a)
    created = check_payout(a)
    route = check_cascade(a)
    check_silence(a, ops)
    check_events(a, created, route)
    check_operations(a, ops)
    check_telemetry(a, created)
    check_limits(a)
    print("All end-to-end checks passed.")


if __name__ == "__main__":
    main()
