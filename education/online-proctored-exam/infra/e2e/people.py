"""Who the checks act as. Author: Animesh Kumar Dubey.

Without AUTH=1 the demo headers of the local profile say who is calling. With it, every person is
created in the development realm of docker-compose.auth.yml and signs in there.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

AUTH = os.getenv("AUTH") == "1"
KEYCLOAK = os.getenv("KEYCLOAK_URL", "http://localhost:8082")
ADMIN_PASSWORD = os.getenv("KEYCLOAK_ADMIN_PASSWORD", "local-development-only")
PASSWORD = os.getenv("EXAM_DEMO_PASSWORD", "local-development-only")
_tokens = {}
_admin = ("", 0)
_lock = threading.Lock()


def identity(user, role, tenant):
    """The headers that name a person."""
    if not AUTH:
        return {"X-Tenant-ID": tenant, "X-User-ID": user, "X-User-Role": role}
    name = f"{user}.{role}.{tenant}"
    with _lock:
        token, ends = _tokens.get(name, ("", 0))
        if ends < time.time():
            answer = sign_in(user, role, tenant)
            token = answer["access_token"]
            _tokens[name] = token, time.time() + answer["expires_in"] - 20
    return {"Authorization": f"Bearer {token}"}


def sign_in(user, role, tenant):
    """Create the person if needed, and return Keycloak's answer with both tokens."""
    name = f"{user}.{role}.{tenant}"
    _create(name, role, tenant)
    return _sign_in("exam", "exam-checks", name, PASSWORD)


def _admin_token():
    global _admin
    token, ends = _admin
    if ends < time.time():
        answer = _sign_in("master", "admin-cli", "admin", ADMIN_PASSWORD)
        token = answer["access_token"]
        _admin = token, time.time() + answer["expires_in"] - 20
    return token


def _create(name, role, tenant):
    person = {
        "username": name,
        "enabled": True,
        "firstName": "Check",
        "lastName": "Person",
        "email": f"{name}@example.test",
        "emailVerified": True,
        "attributes": {"tenant_id": [tenant], "role": [role]},
        "credentials": [{"type": "password", "value": PASSWORD, "temporary": False}],
    }
    headers = {"Authorization": f"Bearer {_admin_token()}", "Content-Type": "application/json"}
    request = urllib.request.Request(
        f"{KEYCLOAK}/admin/realms/exam/users", data=json.dumps(person).encode(), headers=headers
    )
    try:
        urllib.request.urlopen(request, timeout=20).close()
    except urllib.error.HTTPError as error:
        if error.code != 409:  # there already
            raise


def _sign_in(realm, client, user, password):
    form = {"grant_type": "password", "client_id": client, "username": user, "password": password}
    url = f"{KEYCLOAK}/realms/{realm}/protocol/openid-connect/token"
    with urllib.request.urlopen(url, urllib.parse.urlencode(form).encode(), timeout=20) as answer:
        return json.load(answer)
