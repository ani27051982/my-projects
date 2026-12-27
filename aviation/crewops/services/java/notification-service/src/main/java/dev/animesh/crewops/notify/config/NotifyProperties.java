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
 * @param serviceTokenEnabled accept X-Service-Token at all; off by default, on only in local Compose
 * @param relay            delivery loop settings
 * @param ackEscalateAfter a SENT message not acknowledged after this long is escalated
 * @param sandbox          sandbox channel settings
 * @param live             the console's live WebSocket feed
 */
@ConfigurationProperties("crewops.notify")
public record NotifyProperties(String serviceToken,
                               @DefaultValue("false") boolean serviceTokenEnabled,
                               @DefaultValue Relay relay,
                               @DefaultValue("30m") Duration ackEscalateAfter,
                               @DefaultValue Sandbox sandbox,
                               @DefaultValue Live live) {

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

    /**
     * @param enabled         consume events for the live feed
     * @param heartbeat       how often every socket gets {"type":"heartbeat"}
     * @param allowedOrigins  Origin patterns allowed to open the socket
     * @param sendTimeLimit   a socket slower than this to take a message is dropped
     * @param bufferSizeLimit bytes buffered per socket before it is dropped
     * @param roles           realm roles that may open the feed
     */
    public record Live(@DefaultValue("true") boolean enabled,
                       @DefaultValue("15s") Duration heartbeat,
                       @DefaultValue("*") List<String> allowedOrigins,
                       @DefaultValue("5s") Duration sendTimeLimit,
                       @DefaultValue("524288") int bufferSizeLimit,
                       @DefaultValue({"controller", "scheduler", "viewer", "rules-owner", "ml-owner"}) List<String> roles) {
    }

    /** @param failCrews crews the sandbox channel pretends it cannot reach (for demos and tests) */
    public record Sandbox(@DefaultValue("") List<String> failCrews) {
    }
}
