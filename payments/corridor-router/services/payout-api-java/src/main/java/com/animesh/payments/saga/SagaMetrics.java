// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.outbox.OutboxEvent;
import com.animesh.payments.outbox.OutboxRepository;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.atomic.AtomicLong;
import org.springframework.stereotype.Component;

/** Numbers that the alerts watch: payouts that need a person, and events that are not leaving. */
@Component
public class SagaMetrics {
    private final PayoutRepository payouts;
    private final OutboxRepository outbox;
    private final Clock clock;
    private final Duration staleAfter;
    private final AtomicLong held = new AtomicLong();
    private final AtomicLong checking = new AtomicLong();
    private final AtomicLong stuck = new AtomicLong();
    private final AtomicLong kafkaAge = new AtomicLong();
    private final AtomicLong webhookAge = new AtomicLong();
    private final AtomicLong webhooksFailed = new AtomicLong();

    public SagaMetrics(PayoutRepository payouts, OutboxRepository outbox, Clock clock,
            CorridorProperties properties, MeterRegistry meters) {
        this.payouts = payouts;
        this.outbox = outbox;
        this.clock = clock;
        this.staleAfter = properties.saga().staleAfter().multipliedBy(2);
        gauge(meters, "corridor.payouts.held", "Payouts that wait for an operator", held);
        gauge(meters, "corridor.payouts.checking", "Payouts whose partner has not answered", checking);
        gauge(meters, "corridor.payouts.stuck", "Open payouts that the sweep did not get moving", stuck);
        Gauge.builder("corridor.outbox.oldest.seconds", kafkaAge, AtomicLong::get).tag("channel", "kafka")
                .description("Age of the oldest event that has not been sent").register(meters);
        Gauge.builder("corridor.outbox.oldest.seconds", webhookAge, AtomicLong::get).tag("channel", "webhook")
                .description("Age of the oldest event that has not been sent").register(meters);
        gauge(meters, "corridor.outbox.failed", "Webhooks that were given up on", webhooksFailed);
    }

    private static void gauge(MeterRegistry meters, String name, String description, AtomicLong value) {
        Gauge.builder(name, value, AtomicLong::get).description(description).register(meters);
    }

    public void refresh() {
        held.set(payouts.countByStatus(PayoutStatus.HELD));
        checking.set(payouts.countByStatus(PayoutStatus.CHECKING));
        stuck.set(payouts.countByStatusInAndUpdatedAtBefore(SagaRunner.MOVING, clock.instant().minus(staleAfter)));
        kafkaAge.set(age(OutboxEvent.Channel.KAFKA));
        webhookAge.set(age(OutboxEvent.Channel.WEBHOOK));
        webhooksFailed.set(outbox.countByStatus(OutboxEvent.Status.FAILED));
    }

    private long age(OutboxEvent.Channel channel) {
        Instant oldest = outbox.oldestWaiting(channel);
        return oldest == null ? 0 : Duration.between(oldest, clock.instant()).toSeconds();
    }
}
