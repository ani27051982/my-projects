// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.config;

import org.springframework.cloud.gateway.filter.ratelimit.KeyResolver;

/** Opens package-private configuration methods to tests in other packages. */
public final class RateLimitConfigAccess {

    public KeyResolver resolver() {
        return new RateLimitConfig().principalOrIpKeyResolver();
    }
}
