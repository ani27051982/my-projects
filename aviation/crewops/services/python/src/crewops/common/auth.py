"""Checks the caller's access token (JWT) in every Python service, by the same rules as the Java services.

The token comes from Keycloak: signature by the issuer's published keys (JWKS), `iss` equal to OIDC_ISSUER_URI, not
expired, roles from `realm_access.roles`, the person's name from `preferred_username` (else `sub`). Like the Java
services, it does not check the audience. Any role of the operations team may read; a request that starts or changes
something needs controller, scheduler or dispatcher. /health/* and /metrics stay open for probes and Prometheus.

AUTH_ENABLED=false turns the check off, for a run on one machine without Keycloak. It is on unless that is set.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from starlette.concurrency import run_in_threadpool

from crewops.common.http_guards import exempt, send_json

log = logging.getLogger(__name__)

ISSUER = "http://localhost:8180/realms/crewops"  # the same default as the Java services
ACT_ROLES = frozenset({"controller", "scheduler", "dispatcher"})
READ_ROLES = ACT_ROLES | {"viewer", "rules-owner", "ml-owner"}
LEEWAY_S = 60
KEYS_TTL_S = 300.0
KEYS_RETRY_S = 10.0  # an unknown key id or a failed fetch asks the issuer again at most this often


class KeysUnavailable(RuntimeError):
    """The issuer's keys cannot be read, so no token can be checked."""


@dataclass(frozen=True)
class Principal:
    name: str
    roles: frozenset[str]


class TokenVerifier:
    def __init__(
        self,
        issuer: str,
        jwks_uri: str = "",
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.issuer, self.jwks_uri, self.clock = issuer, jwks_uri, clock
        self.http = httpx.Client(timeout=5.0, transport=transport)
        self._keys: dict[str | None, Any] = {}
        self._fetched = self._tried = float("-inf")
        self._lock = threading.Lock()

    def _json(self, url: str) -> dict[str, Any]:
        response = self.http.get(url)
        response.raise_for_status()
        return response.json()

    def _fetch(self) -> None:
        self._tried = self.clock()
        try:
            uri = self.jwks_uri or self._json(f"{self.issuer.rstrip('/')}/.well-known/openid-configuration")["jwks_uri"]
            keys = jwt.PyJWKSet.from_dict(self._json(uri)).keys
        except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as exc:
            log.warning("cannot read the keys of %s: %s", self.issuer, exc)
            return
        self._keys = {k.key_id: k.key for k in keys}
        self._fetched = self._tried

    def _key(self, kid: str | None) -> Any:
        with self._lock:
            now = self.clock()
            stale = kid not in self._keys or now - self._fetched > KEYS_TTL_S
            if stale and now - self._tried >= KEYS_RETRY_S:
                self._fetch()
            if not self._keys:
                raise KeysUnavailable(f"no keys from {self.issuer}")
            if kid not in self._keys:
                raise jwt.InvalidTokenError("unknown signing key")
            return self._keys[kid]

    def verify(self, token: str) -> Principal:
        """Raises jwt.InvalidTokenError for a bad token and KeysUnavailable when the issuer cannot be asked."""
        key = self._key(jwt.get_unverified_header(token).get("kid"))
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=self.issuer,
            leeway=LEEWAY_S,
            options={"verify_aud": False, "require": ["exp", "iss"]},
        )
        realm = claims.get("realm_access")
        roles = realm.get("roles") if isinstance(realm, dict) else None
        name = claims.get("preferred_username") or claims.get("sub")
        if not name:
            raise jwt.InvalidTokenError("the token names nobody")
        return Principal(str(name), frozenset(map(str, roles)) if isinstance(roles, list) else frozenset())


class AuthMiddleware:
    """401 without a valid token, 403 without a fitting role, 503 while the issuer's keys cannot be read. The caller
    is then in `request.state.principal`."""

    def __init__(self, app: Any, verifier: TokenVerifier) -> None:
        self.app = app
        self.verifier = verifier

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or exempt(scope.get("path", "")):
            await self.app(scope, receive, send)
            return
        header = next((v for k, v in scope["headers"] if k == b"authorization"), b"").decode("latin-1")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            await send_json(send, 401, {"detail": "an access token is needed"}, {"WWW-Authenticate": "Bearer"})
            return
        try:
            principal = await run_in_threadpool(self.verifier.verify, token.strip())
        except jwt.PyJWTError as exc:
            log.info("token refused: %s", exc)
            headers = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
            await send_json(send, 401, {"detail": "the access token is not valid"}, headers)
            return
        except KeysUnavailable as exc:
            await send_json(send, 503, {"detail": f"tokens cannot be checked: {exc}"}, {"Retry-After": "10"})
            return
        allowed = READ_ROLES if scope.get("method") in ("GET", "HEAD") else ACT_ROLES
        if not principal.roles & allowed:
            await send_json(send, 403, {"detail": f"needs one of the roles {', '.join(sorted(allowed))}"}, {})
            return
        scope.setdefault("state", {})["principal"] = principal
        await self.app(scope, receive, send)


def verifier_from_env(env: dict[str, str] | None = None) -> TokenVerifier | None:
    """The verifier for OIDC_ISSUER_URI and OIDC_JWK_SET_URI, or None with AUTH_ENABLED=false."""
    env = dict(os.environ) if env is None else env
    if env.get("AUTH_ENABLED", "true").strip().lower() == "false":
        return None
    return TokenVerifier(env.get("OIDC_ISSUER_URI") or ISSUER, env.get("OIDC_JWK_SET_URI", ""))


def caller(request: Any) -> str | None:
    """The signed-in person's name, or None when the check is off."""
    principal = getattr(request.state, "principal", None)
    return principal.name if principal is not None else None
