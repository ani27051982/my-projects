// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Runs the sweep and refreshes the metrics. Off in tests, which call both directly. */
@Component
@ConditionalOnProperty(name = "corridor.saga.scheduler-enabled", havingValue = "true", matchIfMissing = true)
public class SagaScheduler {
    private final SagaRunner sagas;
    private final SagaMetrics metrics;

    public SagaScheduler(SagaRunner sagas, SagaMetrics metrics) {
        this.sagas = sagas;
        this.metrics = metrics;
    }

    @Scheduled(fixedDelayString = "${corridor.saga.sweep-interval:PT1M}",
            initialDelayString = "${corridor.saga.sweep-delay:PT1M}")
    public void sweep() {
        sagas.sweep();
    }

    @Scheduled(fixedDelayString = "${corridor.saga.metrics-interval:PT10S}")
    public void refreshMetrics() {
        metrics.refresh();
    }
}
