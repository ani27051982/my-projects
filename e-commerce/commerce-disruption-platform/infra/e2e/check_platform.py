#!/usr/bin/env python3
# Author: Animesh Kumar Dubey
"""End-to-end check of the running platform: Keycloak sign-in, the Java API and Kafka intake.

It signs in the way the console does (Authorization Code flow with PKCE, no password grant),
checks the access token carries the tenant and realm roles the API needs, and then calls the API
with real tokens: idempotent case creation, tenant listing, role and policy checks on approvals,
CORS for the console origin and, with --event-summary, a case opened from a Kafka event.
Standard library only, so it runs anywhere Python 3 does.

Usage:
  python3 check_platform.py --keycloak http://localhost:8081 [--api http://localhost:8080]
                            [--event-summary "text of an event already sent to Kafka"]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import http.cookiejar
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REALM_FILE = Path(__file__).resolve().parents[1] / "keycloak" / "commerce-realm.json"
CLIENT_ID = "commerce-console"
REDIRECT_URI = "http://localhost:3000/"
CONSOLE_ORIGIN = "http://localhost:3000"


class _StopAtConsole(urllib.request.HTTPRedirectHandler):
    """Follow Keycloak's own redirects, but stop at the console redirect that carries the code."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if newurl.startswith(REDIRECT_URI):
            raise _CodeRedirect(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _CodeRedirect(Exception):
    def __init__(self, location: str) -> None:
        super().__init__(location)
        self.location = location


class _BrowserCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    """Browsers treat http://localhost as a secure context and send Secure cookies there."""

    def return_ok_secure(self, cookie, request):
        host = urllib.parse.urlparse(request.get_full_url()).hostname
        return host in {"localhost", "127.0.0.1"} or super().return_ok_secure(cookie, request)


def _realm_password(username: str) -> str:
    realm = json.loads(REALM_FILE.read_text(encoding="utf-8"))
    user = next(item for item in realm["users"] if item["username"] == username)
    return user["credentials"][0]["value"]


def sign_in(keycloak: str, username: str) -> str:
    """Run the browser's PKCE sign-in with a cookie jar and return the access token."""
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    state = secrets.token_urlsafe(16)
    base = f"{keycloak.rstrip('/')}/realms/commerce/protocol/openid-connect"
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar(_BrowserCookiePolicy())), _StopAtConsole()
    )
    query = urllib.parse.urlencode(
        {
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": "openid",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    page = opener.open(f"{base}/auth?{query}", timeout=30).read().decode()
    match = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page)
    if not match:
        raise SystemExit("Keycloak did not show its login form")
    form = urllib.parse.urlencode(
        {"username": username, "password": _realm_password(username), "credentialId": ""}
    ).encode()
    try:
        opener.open(html.unescape(match.group(1)), data=form, timeout=30)
        raise SystemExit(f"Sign-in as {username} did not redirect back to the console")
    except _CodeRedirect as redirect:
        params = urllib.parse.parse_qs(urllib.parse.urlparse(redirect.location).query)
    if params.get("state") != [state] or "code" not in params:
        raise SystemExit("The console redirect had no code or a wrong state")
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "code": params["code"][0],
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        }
    ).encode()
    with urllib.request.urlopen(f"{base}/token", data=body, timeout=30) as response:
        return json.loads(response.read())["access_token"]


def claims(token: str) -> dict:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def call(method: str, url: str, token: str | None = None, body: dict | None = None,
         headers: dict | None = None) -> tuple[int, dict, dict]:
    request = urllib.request.Request(url, method=method, headers=dict(headers or {}))
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, data=data, timeout=30) as response:
            raw = response.read()
            return response.status, dict(response.headers), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {}
        return error.code, dict(error.headers), parsed


def check(condition: bool, message: str) -> None:
    print(("PASS " if condition else "FAIL ") + message)
    if not condition:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keycloak", required=True)
    parser.add_argument("--api")
    parser.add_argument("--event-summary")
    args = parser.parse_args()
    issuer = f"{args.keycloak.rstrip('/')}/realms/commerce"

    analyst = sign_in(args.keycloak, "analyst")
    approver = sign_in(args.keycloak, "approver")
    analyst_claims, approver_claims = claims(analyst), claims(approver)
    check(analyst_claims.get("iss") == issuer, f"analyst token issuer is {issuer}")
    check(analyst_claims.get("tenant_id") == "demo-retail", "analyst token has tenant_id demo-retail")
    check("OPS_ANALYST" in analyst_claims.get("realm_access", {}).get("roles", []),
          "analyst token has the OPS_ANALYST realm role")
    check(approver_claims.get("tenant_id") == "demo-retail", "approver token has the same tenant")
    check("APPROVER" in approver_claims.get("realm_access", {}).get("roles", []),
          "approver token has the APPROVER realm role")
    if not args.api:
        return

    api = args.api.rstrip("/")
    status, _, _ = call("GET", f"{api}/api/v1/cases")
    check(status == 401, "API refuses a request without a token (401)")
    case_body = {"disruptionType": "carrier_outage", "summary": f"Hub closed (e2e {secrets.token_hex(4)})"}
    key = {"Idempotency-Key": f"e2e-{secrets.token_hex(8)}"}
    status, _, created = call("POST", f"{api}/api/v1/cases", analyst, case_body, key)
    check(status == 201 and created.get("status") == "OPEN", "analyst creates a case (201)")
    status, headers, again = call("POST", f"{api}/api/v1/cases", analyst, case_body, key)
    replayed = {name.lower(): value for name, value in headers.items()}.get("idempotent-replayed")
    check(status == 200 and again.get("id") == created["id"] and replayed == "true",
          "repeating the same Idempotency-Key returns the same case (200, replayed)")
    status, _, cases = call("GET", f"{api}/api/v1/cases", analyst)
    check(status == 200 and any(item["id"] == created["id"] for item in cases),
          "analyst lists the case in the demo-retail tenant")
    status, _, _ = call("POST", f"{api}/api/v1/cases/{created['id']}/approvals", analyst,
                        {"decision": "APPROVED", "reason": "e2e"})
    check(status == 403, "analyst cannot record a decision (403)")
    approval = {"decision": "APPROVED", "reason": "Checked end to end",
                "actionType": "reroute_inventory", "estimatedCost": 9000}
    status, _, refused = call("POST", f"{api}/api/v1/cases/{created['id']}/approvals", approver, approval)
    check(status == 422 and refused.get("code") == "POLICY_CHECK_FAILED",
          "policy refuses a cost above the demo-retail limit (422)")
    approval["estimatedCost"] = 1200
    status, _, decision = call("POST", f"{api}/api/v1/cases/{created['id']}/approvals", approver, approval)
    check(status == 201 and decision.get("decision") == "APPROVED" and decision.get("policyVersion"),
          "approver records a decision that passes policy (201)")
    status, headers, _ = call(
        "OPTIONS", f"{api}/api/v1/cases",
        headers={"Origin": CONSOLE_ORIGIN, "Access-Control-Request-Method": "GET",
                 "Access-Control-Request-Headers": "authorization"},
    )
    allowed = {key.lower(): value for key, value in headers.items()}.get(
        "access-control-allow-origin")
    check(status == 200 and allowed == CONSOLE_ORIGIN, "CORS allows the console origin")

    if args.event_summary:
        deadline = time.time() + 90
        matching: list = []
        while time.time() < deadline and not matching:
            _, _, cases = call("GET", f"{api}/api/v1/cases", analyst)
            matching = [item for item in cases if item.get("summary") == args.event_summary]
            if not matching:
                time.sleep(2)
        check(len(matching) == 1, "a Kafka event opened exactly one case in the demo-retail tenant")
        status, _, timeline = call("GET", f"{api}/api/v1/cases/{matching[0]['id']}/events", approver)
        check(status == 200 and len(timeline) == 1 and timeline[0].get("source") == "carrier",
              "the case timeline shows the event")
        entry = timeline[0] if timeline else {}
        check(entry.get("urgency") in {"urgent", "routine", "informational"}
              and isinstance(entry.get("anomalous"), bool)
              and isinstance(entry.get("anomalyScore"), (int, float)),
              "the event carries the agent service's ML triage and anomaly score")


if __name__ == "__main__":
    main()
