// Author: Animesh Kumar Dubey
package com.animesh.commerce.security;

import java.util.Collection;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.oauth2.jwt.Jwt;

/** Lets tests in other packages map roles the way the application does. */
public final class SecurityTestAccess {
    private SecurityTestAccess() {
    }

    public static Collection<GrantedAuthority> authorities(Jwt jwt) {
        return SecurityConfiguration.authorities(jwt);
    }
}
