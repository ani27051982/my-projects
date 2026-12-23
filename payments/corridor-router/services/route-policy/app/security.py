# Author: Animesh Kumar Dubey
"""Service identity: callers present a short-lived Keycloak token instead of a shared secret.

The payout API signs in with its own client (OAuth 2.0 client credentials) and sends the token with
every call. Two realm roles matter here: "route-caller" may ask for routes and report outcomes, and
"route-admin" may also use the kill switch and the rollout controls.
"""

from __future__ import annotations

from collections.abc import Callable

import jwt
from fastapi import HTTPException, Request

CALLER = "route-caller"
ADMIN = "route-admin"


class ServiceAuth:
    """Checks tokens. Without a key address, calls are open and admin calls are refused."""

    def __init__(self, jwks_url: str | None, issuer: str | None, audience: str) -> None:
        self.issuer = issuer
        self.audience = audience
        self.keys = jwt.PyJWKClient(jwks_url, cache_keys=True, timeout=3) if jwks_url else None

    def claims(self, authorization: str | None) -> dict:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "a service token is required")
        try:
            key = self.keys.get_signing_key_from_jwt(token).key
            return jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.PyJWKClientConnectionError as exc:
            raise HTTPException(503, "the token keys cannot be fetched") from exc
        except jwt.PyJWTError as exc:
            raise HTTPException(401, "the service token is not valid") from exc

    def require(self, role: str) -> Callable[[Request], None]:
        def check(request: Request) -> None:
            if self.keys is None:
                if role == ADMIN:
                    raise HTTPException(403, "admin calls need OIDC to be configured")
                return
            access = self.claims(request.headers.get("Authorization")).get("realm_access")
            if role not in (access or {}).get("roles", []):
                raise HTTPException(403, f"this needs the role {role}")

        return check
