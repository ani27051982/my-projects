# Author: Animesh Kumar Dubey
"""Service identity: the Java API presents a short-lived Keycloak token, not a shared secret.

The API signs in with its own client (OAuth 2.0 client credentials). Its token must be signed by
Keycloak, meant for this service (audience) and carry the realm role ``agent-caller``.
"""

from __future__ import annotations

import os

import jwt
from fastapi import HTTPException, Request

ROLE = "agent-caller"


class ServiceAuth:
    """Checks tokens. Without a key address every call is refused, never let through."""

    def __init__(self, jwks_url: str, issuer: str, audience: str = "agent-service") -> None:
        self.issuer = issuer
        self.audience = audience
        self.keys = jwt.PyJWKClient(jwks_url, cache_keys=True, timeout=3) if jwks_url else None

    @classmethod
    def from_environment(cls) -> ServiceAuth:
        return cls(
            os.getenv("OIDC_JWK_SET_URI", "").strip(),
            os.getenv("OIDC_ISSUER_URI", "").strip(),
            os.getenv("OIDC_AUDIENCE", "").strip() or "agent-service",
        )

    def __call__(self, request: Request) -> None:
        if self.keys is None:
            raise HTTPException(503, {"code": "SERVICE_AUTH_NOT_CONFIGURED"})
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, {"code": "SERVICE_AUTH_FAILED"})
        try:
            claims = jwt.decode(
                token,
                self.keys.get_signing_key_from_jwt(token).key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.PyJWKClientConnectionError as error:
            raise HTTPException(503, {"code": "TOKEN_KEYS_UNAVAILABLE"}) from error
        except jwt.PyJWTError as error:
            raise HTTPException(401, {"code": "SERVICE_AUTH_FAILED"}) from error
        if ROLE not in (claims.get("realm_access") or {}).get("roles", []):
            raise HTTPException(403, {"code": "SERVICE_ROLE_MISSING"})
