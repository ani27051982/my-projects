# Author: Animesh Kumar Dubey
"""End-to-end check of the running Docker Compose stack. Uses only the standard library."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid


def call(method: str, url: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"null")


def check(condition: bool, message: str) -> None:
    if not condition:
        print(f"FAILED: {message}", file=sys.stderr)
        sys.exit(1)
    print(f"ok: {message}")


def payout(api: str, key: str, account: str, amount: float = 2500, name: str = "Asha Rao"):
    body = {
        "amount": amount,
        "sourceCurrency": "INR",
        "targetCurrency": "EUR",
        "purpose": "FAMILY",
        "beneficiaryName": name,
        "beneficiaryAccount": account,
    }
    headers = {"X-Api-Key": key, "Idempotency-Key": f"e2e-{uuid.uuid4()}"}
    return call("POST", f"{api}/api/v1/payouts", body, headers), body, headers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8080")
    parser.add_argument("--policy", default="http://localhost:8000")
    parser.add_argument("--key", default="local-demo-key")
    args = parser.parse_args()

    status, info = call("GET", f"{args.policy}/v1/policy")
    check(status == 200 and info["mode"] == "bandit", "route policy serves the trained bandit")
    check(info["report"]["promote"] is True, "the shipped model passed the off-policy gate")

    status, _ = call("GET", f"{args.api}/api/v1/routes?corridor=INR-EUR&amount=500")
    check(status == 401, "the payout API refuses a request without an API key")

    (status, created), body, headers = payout(args.api, args.key, "DE89370400440532013000")
    check(status == 201, f"payout created ({created.get('status')})")
    decision = created["decisions"][0]
    check(decision["policyVersion"].startswith("bandit-"), "the bandit chose the route")
    check(
        abs(sum(json.loads(decision["propensities"]).values()) - 1) < 1e-6,
        "propensities sum to one",
    )

    status, replay = call("POST", f"{args.api}/api/v1/payouts", body, headers)
    check(status == 200 and replay["id"] == created["id"], "a replay returns the same payout")

    (status, soft), _, _ = payout(args.api, args.key, "TEST-SOFT-FIRST-42")
    check(soft["attempts"][0]["status"] == "SOFT_FAILED", "the first attempt soft-failed")
    check(len(soft["attempts"]) >= 2, "the orchestrator cascaded to another route")
    first, second = soft["decisions"][0]["chosenRoute"], soft["decisions"][1]["chosenRoute"]
    check(first != second, "the cascade did not retry the same route")

    (status, rejected), _, _ = payout(args.api, args.key, "ACC1", name="Blocked Test Person")
    check(rejected["status"] == "REJECTED", "compliance rejected a sanctioned test name")

    status, health = call("GET", f"{args.policy}/v1/partners/health")
    check(status == 200 and len(health) >= 1, "partner health was recorded from outcomes")

    call("POST", f"{args.policy}/v1/admin/kill-switch?enabled=true")
    (status, killed), _, _ = payout(args.api, args.key, "DE89370400440532013000")
    check(killed["decisions"][0]["mode"] == "kill-switch", "the kill switch routes by the rule")
    call("POST", f"{args.policy}/v1/admin/kill-switch?enabled=false")
    print("All end-to-end checks passed.")


if __name__ == "__main__":
    main()
