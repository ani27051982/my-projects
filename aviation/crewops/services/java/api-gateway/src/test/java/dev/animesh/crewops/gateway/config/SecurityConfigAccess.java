// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.config;

import org.springframework.security.oauth2.jwt.ReactiveJwtDecoder;

/** Opens package-private configuration methods to tests in other packages. */
public final class SecurityConfigAccess {

    public ReactiveJwtDecoder decoder(GatewayProperties props) {
        return new SecurityConfig().jwtDecoder(props);
    }
}
