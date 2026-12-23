// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.config;

import java.time.Duration;
import java.time.Instant;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * roster-service settings.
 *
 * @param serviceToken        shared secret accepted in X-Service-Token (blank disables it)
 * @param serviceTokenEnabled accept X-Service-Token at all; off by default, on only in local Compose.
 *                            Everywhere else crew-ops-api presents a Keycloak client-credentials token
 * @param dutyTtl      base TTL of crew:duty:{crewId}; up to 10% jitter is added
 * @param asOf         instant the rolling duty totals are computed at; empty means now (set it when
 *                     replaying a sandbox day)
 * @param outbox       outbox relay settings
 */
@ConfigurationProperties("crewops.roster")
public record RosterProperties(String serviceToken,
                               @DefaultValue("false") boolean serviceTokenEnabled,
                               @DefaultValue("24h") Duration dutyTtl,
                               Instant asOf,
                               @DefaultValue Outbox outbox) {

    public record Outbox(@DefaultValue("true") boolean enabled,
                         @DefaultValue("50") int batchSize,
                         @DefaultValue("10s") Duration sendTimeout) {
    }
}
