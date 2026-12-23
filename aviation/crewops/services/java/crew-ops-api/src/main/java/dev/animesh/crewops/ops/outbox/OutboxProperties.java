// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.outbox;

import java.time.Duration;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * @param enabled     run the scheduled relay
 * @param batchSize   most rows published per poll
 * @param sendTimeout how long one Kafka send may take
 */
@ConfigurationProperties("crewops.ops.outbox")
public record OutboxProperties(@DefaultValue("true") boolean enabled,
                               @DefaultValue("100") int batchSize,
                               @DefaultValue("10s") Duration sendTimeout) {
}
