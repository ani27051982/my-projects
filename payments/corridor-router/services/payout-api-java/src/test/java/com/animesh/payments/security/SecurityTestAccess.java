// Author: Animesh Kumar Dubey
package com.animesh.payments.security;

import java.util.Collection;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.oauth2.jwt.Jwt;

/** Opens the package-private helpers of SecurityConfiguration to tests in other packages. */
public final class SecurityTestAccess {
    private SecurityTestAccess() {
    }

    public static Collection<GrantedAuthority> authorities(Jwt jwt) {
        return SecurityConfiguration.authorities(jwt);
    }

    public static String name(Jwt jwt) {
        return SecurityConfiguration.operatorName(jwt);
    }
}
