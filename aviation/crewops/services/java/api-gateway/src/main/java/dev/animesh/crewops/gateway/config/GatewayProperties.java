// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.config;

import java.util.List;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * Gateway settings that are not route definitions.
 *
 * @param oidc         where Keycloak tokens are checked
 * @param queryTokenPaths path prefixes where a browser may send the token as ?access_token= because it cannot
 *                     set an Authorization header (WebSocket upgrades)
 */
@ConfigurationProperties("crewops.gateway")
public record GatewayProperties(@DefaultValue Oidc oidc,
                                @DefaultValue("/ws/") List<String> queryTokenPaths) {

    /**
     * @param issuerUri  expected {@code iss} of every token; also used for discovery when no JWKS URI is given
     * @param jwkSetUri  optional JWKS URI; set it when the gateway reaches Keycloak by another host name than
     *                   the one in the issuer (for example inside Docker Compose)
     */
    public record Oidc(@DefaultValue("http://localhost:8180/realms/crewops") String issuerUri,
                       @DefaultValue("") String jwkSetUri) {
    }
}
