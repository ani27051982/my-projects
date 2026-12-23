// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import java.time.Duration;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * crew-ops-api settings.
 *
 * @param rosterBaseUrl      roster-service base URL
 * @param rosterServiceToken shared secret sent as X-Service-Token to roster-service
 * @param mlflowBaseUrl      MLflow tracking server base URL
 * @param scenarioDeadline   how long the solver gets for a scenario
 * @param idempotencyTtl     base TTL of idem:{key}; up to 10% jitter is added
 * @param sseTimeout         how long one server-sent-events connection stays open
 */
@ConfigurationProperties("crewops.ops")
public record OpsProperties(@DefaultValue("http://localhost:8082") String rosterBaseUrl,
                            String rosterServiceToken,
                            @DefaultValue("http://localhost:5000") String mlflowBaseUrl,
                            @DefaultValue("60s") Duration scenarioDeadline,
                            @DefaultValue("24h") Duration idempotencyTtl,
                            @DefaultValue("30m") Duration sseTimeout) {
}
