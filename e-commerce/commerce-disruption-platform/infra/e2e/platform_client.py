# Author: Animesh Kumar Dubey
"""What the end-to-end check, the load test and the failure tests share: signing in the way the
console does, calling the API through the gateway, and looking at the platform from the outside.

Standard library only, so it runs anywhere Python 3 does.
"""

from __future__ import annotations

import base64
import hashlib
import html
import http.cookiejar
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
REALM_FILE = ROOT / "infra/keycloak/commerce-realm.json"
CONSOLE = "http://localhost:3000"
KEYCLOAK = "http://localhost:8081"
REDIRECT_URI = f"{CONSOLE}/"
CLIENT_ID = "commerce-console"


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
        return urllib.parse.urlparse(request.get_full_url()).hostname == "localhost"


def realm_password(username: str) -> str:
    realm = json.loads(REALM_FILE.read_text(encoding="utf-8"))
    user = next(item for item in realm["users"] if item["username"] == username)
    return user["credentials"][0]["value"]


def sign_in(username: str, password: str | None = None) -> str:
    """The access token of a user of the local realm."""
    return browser_sign_in(username, password)["access_token"]


def browser_sign_in(username: str, password: str | None = None) -> dict:
    """Authorization Code flow with PKCE, like the browser. Returns all tokens."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    state = secrets.token_urlsafe(16)
    base = f"{KEYCLOAK}/realms/commerce/protocol/openid-connect"
    cookies = http.cookiejar.CookieJar(_BrowserCookiePolicy())
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cookies), _StopAtConsole()
    )
    query = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": "openid",
        "state": state,
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }
    page = opener.open(f"{base}/auth?{urllib.parse.urlencode(query)}", timeout=30).read().decode()
    match = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page)
    if not match:
        raise SystemExit("Keycloak did not show its login form")
    form = {
        "username": username,
        "password": password or realm_password(username),
        "credentialId": "",
    }
    try:
        action = html.unescape(match.group(1))
        opener.open(action, data=urllib.parse.urlencode(form).encode(), timeout=30)
        raise SystemExit(f"Sign-in as {username} did not redirect back to the console")
    except _CodeRedirect as redirect:
        params = urllib.parse.parse_qs(urllib.parse.urlparse(redirect.location).query)
    if params.get("state") != [state] or "code" not in params:
        raise SystemExit("The console redirect had no code or a wrong state")
    exchange = {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": params["code"][0],
        "redirect_uri": REDIRECT_URI,
        "code_verifier": verifier,
    }
    body = urllib.parse.urlencode(exchange).encode()
    with urllib.request.urlopen(f"{base}/token", data=body, timeout=30) as response:
        return json.loads(response.read())


def claims(token: str) -> dict:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


class Answer:
    """Status, headers with lower-case names, and the body: JSON when it is JSON, or text."""

    def __init__(self, status: int, headers: Any, raw: bytes) -> None:
        self.status = status
        self.headers = {name.lower(): value for name, value in headers.items()}
        self.text = raw.decode("utf-8", "replace")
        try:
            self.body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            self.body = {}

    def __getitem__(self, name: str) -> Any:
        return self.body[name]


def call(
    method: str,
    url: str,
    token: str | None = None,
    body: Any = None,
    headers: dict | None = None,
    timeout: float = 30,
) -> Answer:
    """Call any address. A path alone goes to the gateway."""
    url = f"{CONSOLE}{url}" if url.startswith("/") else url
    request = urllib.request.Request(url, method=method, headers=dict(headers or {}))
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        request.data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return Answer(response.status, response.headers, response.read())
    except urllib.error.HTTPError as error:
        return Answer(error.code, error.headers, error.read())
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        return Answer(0, {}, str(error).encode())


def progress(case_id: str, investigation_id: str, token: str) -> Iterator[tuple[str, str]]:
    """The live steps of an investigation as (event, data), until it has finished."""
    path = f"/api/v1/cases/{case_id}/investigations/{investigation_id}/stream"
    request = urllib.request.Request(f"{CONSOLE}{path}")
    request.add_header("Authorization", f"Bearer {token}")
    event = ""
    with urllib.request.urlopen(request, timeout=120) as stream:
        for raw in stream:
            name, _, value = raw.decode().rstrip("\r\n").partition(":")
            if name == "event":
                event = value.strip()
            elif name == "data":
                yield event, value.strip()


def open_case(token: str, summary: str, kind: str = "supplier_delay") -> dict:
    key = {"Idempotency-Key": f"test-{secrets.token_hex(12)}"}
    answer = call("POST", "/api/v1/cases", token, {"disruptionType": kind, "summary": summary}, key)
    check(answer.status == 201, f"a case was opened ({answer.status})", quiet=True)
    return answer.body


def investigation_input(sku: str = "SKU-42") -> dict:
    signal = {
        "source": "supplier",
        "entity_id": "supplier-7",
        "description": "Shipment ETA moved by two days.",
        "observed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "attributes": {"on_hand_units": 40, "daily_demand_units": 25, "supplier_delay_hours": 48},
    }
    return {"affectedSkus": [sku], "region": "west", "signals": [signal]}


def compose(*command: str, stdin: str | None = None) -> str:
    """Run something inside one of the containers of this project."""
    done = subprocess.run(
        ["docker", "compose", *command], cwd=ROOT, input=stdin, capture_output=True, text=True
    )
    if done.returncode:
        raise SystemExit(f"docker compose {' '.join(command)} failed: {done.stderr[-500:]}")
    return done.stdout.strip()


def sql(query: str) -> str:
    client = ["postgres", "psql", "-U", "commerce", "-d", "commerce", "-Atc"]
    answer = compose("exec", "-T", *client, f"SET search_path TO commerce; {query}")
    return answer.removeprefix("SET\n")


def send_events(events: list[dict]) -> None:
    lines = "".join(json.dumps(event) + "\n" for event in events)
    topic = "commerce.operational-events"
    compose("exec", "-T", "kafka", "rpk", "topic", "produce", topic, stdin=lines)


def metric(expression: str) -> list[dict]:
    """What Prometheus answers to an expression."""
    query = urllib.parse.urlencode({"query": expression})
    answer = call("GET", f"http://localhost:9090/api/v1/query?{query}")
    return answer["data"]["result"] if answer.status == 200 else []


def check(condition: Any, message: str, quiet: bool = False) -> None:
    if not condition:
        print(f"FAILED: {message}", flush=True)
        sys.exit(1)
    if not quiet:
        print(f"ok: {message}", flush=True)


def wait_for(look: Callable[[], Any], message: str, seconds: float = 90, every: float = 1.0) -> Any:
    """Ask again until there is a result, and stop everything when there is none in time."""
    until = time.monotonic() + seconds
    while not (found := look()):
        if time.monotonic() > until:
            check(False, f"{message} (waited {seconds:.0f} s)")
        time.sleep(every)
    check(True, message)
    return found
