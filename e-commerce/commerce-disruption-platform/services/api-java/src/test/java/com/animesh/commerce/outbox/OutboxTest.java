// Author: Animesh Kumar Dubey
package com.animesh.commerce.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.animesh.commerce.PlatformTest;
import com.animesh.commerce.casework.DisruptionCase;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import java.time.Duration;
import java.util.concurrent.CompletableFuture;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.kafka.core.KafkaOperations;
import org.springframework.transaction.support.TransactionTemplate;

class OutboxTest extends PlatformTest {
    @Autowired private OutboxRepository outbox;
    @Autowired private OutboxWriter writer;
    @Autowired private OutboxRelay relay;
    @Autowired private Tracer tracer;
    @Autowired private TransactionTemplate transaction;

    @BeforeEach
    void empty() {
        outbox.deleteAll();
    }

    private void add(String id) {
        transaction.executeWithoutResult(tx -> writer.add(id, "test.topic", "key", java.util.Map.of("id", id)));
    }

    @Test
    @SuppressWarnings("unchecked")
    void nothingIsLostWhileTheBrokerIsAway() {
        KafkaOperations<Object, Object> broken = mock(KafkaOperations.class);
        when(broken.send(any(ProducerRecord.class)))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("x".repeat(600))))
                .thenThrow(new IllegalStateException("no metadata"));
        SimpleMeterRegistry meters = new SimpleMeterRegistry();
        OutboxRelay away = new OutboxRelay(outbox, broken, transaction, clock, meters);
        assertThat(meters.get("commerce.outbox.oldest.seconds").gauge().value()).isZero();
        add("a");
        assertThat(away.relayDue()).isEqualTo(1);
        assertThat(away.relayDue()).as("waits before the next try").isZero();
        clock.forward(Duration.ofSeconds(3));
        assertThat(away.relayDue()).isEqualTo(1);
        assertThat(meters.get("commerce.outbox.oldest.seconds").gauge().value()).isGreaterThan(2);
        OutboxEvent waiting = outbox.findByAggregateIdOrderByCreatedAt("a").get(0);
        assertThat(waiting.getAttempts()).isEqualTo(2);
        assertThat(waiting.getLastError()).contains("no metadata");
        assertThat(waiting.getNextAttemptAt()).isAfter(clock.instant().plusSeconds(2));

        clock.forward(Duration.ofSeconds(10));
        assertThat(relay.relayDue()).isEqualTo(1);
        OutboxEvent sent = outbox.findByAggregateIdOrderByCreatedAt("a").get(0);
        assertThat(sent.getStatus()).isEqualTo(OutboxEvent.Status.SENT);
        assertThat(sent.getId()).isNotNull();
        assertThat(sent.getLastError()).isNull();
        assertThat(find("test.topic", value -> value.contains("\"a\"")).key()).isEqualTo("key");
    }

    @Test
    @SuppressWarnings("unchecked")
    void aLaterMessageOfTheSameCaseWaitsForTheEarlierOne() {
        KafkaOperations<Object, Object> broken = mock(KafkaOperations.class);
        when(broken.send(any(ProducerRecord.class)))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("away")));
        OutboxRelay away = new OutboxRelay(outbox, broken, transaction, clock, new SimpleMeterRegistry());
        add("opened");
        add("decided");
        transaction.executeWithoutResult(tx -> writer.add("other", "test.topic", "other-key", java.util.Map.of()));
        assertThat(away.relayDue()).as("the first of each key").isEqualTo(2);
        assertThat(relay.relayDue()).as("nothing overtakes a message that waits").isZero();

        clock.forward(Duration.ofSeconds(3));
        assertThat(relay.relayDue()).isEqualTo(2);
        assertThat(state("opened")).isEqualTo(OutboxEvent.Status.SENT);
        assertThat(state("decided")).isEqualTo(OutboxEvent.Status.PENDING);
        assertThat(relay.relayDue()).isEqualTo(1);
        assertThat(state("decided")).isEqualTo(OutboxEvent.Status.SENT);
    }

    private OutboxEvent.Status state(String id) {
        return outbox.findByAggregateIdOrderByCreatedAt(id).get(0).getStatus();
    }

    @Test
    void theWaitGrowsToFiveMinutesAndSentMessagesAreRemovedAfterAWeek() {
        OutboxEvent event = new OutboxEvent("b", "t", "k", "{}", null, clock.instant());
        for (int i = 0; i < 30; i++) event.failed("down", clock.instant());
        assertThat(Duration.between(clock.instant(), event.getNextAttemptAt())).isLessThanOrEqualTo(Duration.ofMinutes(5))
                .isGreaterThan(Duration.ofMinutes(4));
        add("c");
        relay.relayDue();
        assertThat(relay.cleanUp()).isZero();
        clock.forward(Duration.ofDays(8));
        assertThat(relay.cleanUp()).isEqualTo(1);
    }

    @Test
    void theTraceOfTheRequestTravelsWithTheMessage() {
        Span span = tracer.nextSpan().start();
        try (Tracer.SpanInScope ignored = tracer.withSpan(span)) {
            add("traced");
        } finally {
            span.end();
        }
        relay.relayDue();
        var sent = find("test.topic", value -> value.contains("traced"));
        assertThat(new String(sent.headers().lastHeader("traceparent").value()))
                .isEqualTo("00-" + span.context().traceId() + "-" + span.context().spanId() + "-01");
        add("alone");
        relay.relayDue();
        assertThat(find("test.topic", value -> value.contains("alone")).headers().lastHeader("traceparent")).isNull();
    }

    @Test
    void caseMessagesCanBeSwitchedOff() {
        OutboxWriter quiet = new OutboxWriter(outbox, JSON, clock, Tracer.NOOP, false);
        quiet.caseChanged(new DisruptionCase("case-1", "t", "carrier_outage", "s", "u", null, null, clock.instant()));
        assertThat(outbox.count()).isZero();
    }
}
