// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import java.time.Duration;
import java.util.List;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * notification-service settings.
 *
 * @param serviceToken     shared secret accepted in X-Service-Token (blank disables it)
 * @param relay            delivery loop settings
 * @param ackEscalateAfter a SENT message not acknowledged after this long is escalated
 * @param sandbox          sandbox channel settings
 */
@ConfigurationProperties("crewops.notify")
public record NotifyProperties(String serviceToken,
                               @DefaultValue Relay relay,
                               @DefaultValue("30m") Duration ackEscalateAfter,
                               @DefaultValue Sandbox sandbox) {

    /**
     * @param enabled     run the scheduled loop
     * @param batchSize   most messages delivered per poll
     * @param maxAttempts after this many failed tries a message is UNDELIVERED
     * @param baseBackoff wait after the first failure; doubled after each further failure
     * @param maxBackoff  longest wait between tries
     * @param lease       how long a claimed message is hidden from other pollers
     */
    public record Relay(@DefaultValue("true") boolean enabled,
                        @DefaultValue("100") int batchSize,
                        @DefaultValue("6") int maxAttempts,
                        @DefaultValue("5s") Duration baseBackoff,
                        @DefaultValue("10m") Duration maxBackoff,
                        @DefaultValue("60s") Duration lease) {
    }

    /** @param failCrews crews the sandbox channel pretends it cannot reach (for demos and tests) */
    public record Sandbox(@DefaultValue("") List<String> failCrews) {
    }
}
