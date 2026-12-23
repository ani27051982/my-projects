// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;

/** @param claimFor longer than any single send can take, or two replicas could send one event */
@ConfigurationProperties("corridor.outbox")
public record OutboxProperties(int batch, Duration claimFor, Duration keepSentFor) {
    public OutboxProperties {
        batch = batch <= 0 ? 50 : batch;
        claimFor = claimFor == null ? Duration.ofSeconds(60) : claimFor;
        keepSentFor = keepSentFor == null ? Duration.ofDays(7) : keepSentFor;
    }
}
