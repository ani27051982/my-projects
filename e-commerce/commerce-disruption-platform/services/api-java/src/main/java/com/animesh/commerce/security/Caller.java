// Author: Animesh Kumar Dubey
package com.animesh.commerce.security;

import org.springframework.security.oauth2.jwt.Jwt;

/** Who is calling, read from the signed token and from nowhere else. */
public final class Caller {
    private Caller() {
    }

    /** The caller's tenant. A token without one can't reach any data. */
    public static String tenant(Jwt jwt) {
        String value = jwt.getClaimAsString("tenant_id");
        if (value == null || value.isBlank()) throw new TenantMissingException();
        return value;
    }

    /** Mapped to 403 TENANT_SCOPE_REQUIRED. */
    public static class TenantMissingException extends RuntimeException { }
}
