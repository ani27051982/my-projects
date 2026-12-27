// Author: Animesh Kumar Dubey
package com.animesh.exam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.timeout;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.exam.outbox.OutboxEventDocument;
import com.animesh.exam.outbox.OutboxRelay;
import com.animesh.exam.outbox.OutboxService;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.IntStream;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.errors.SaslAuthenticationException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.kafka.KafkaException;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.IllegalTransactionStateException;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** The relay with a broker that this test controls. The service's own relay sleeps here. */
@TestPropertySource(properties = {"outbox.poll-delay=86400000", "spring.mongodb.database=outbox_test"})
class OutboxTest extends IntegrationTest {
    /** 50 batches of 100 events. */
    private static final int EVENTS_PER_RUN = 5_000;
    @Autowired OutboxService service;
    @Autowired Tracer tracer;
    @Autowired PlatformTransactionManager transactions;
    private final ConcurrentLinkedQueue<String> sent = new ConcurrentLinkedQueue<>();
    private final AtomicInteger asked = new AtomicInteger();
    private final SimpleMeterRegistry metrics = new SimpleMeterRegistry();
    private volatile boolean brokerIsUp = true;
    private volatile RuntimeException failure = new IllegalStateException("broker is down");

    @BeforeEach
    void emptyOutbox() { mongo.remove(new Query(), OutboxEventDocument.class); }

    @Test
    void anEventNeedsTheTransactionOfTheChangeItReports() {
        assertThatThrownBy(() -> service.enqueue("topic", "a", tenant, Map.of())).isInstanceOf(IllegalTransactionStateException.class);
    }

    @Test
    void theTraceOfTheRequestTravelsWithTheMessage() {
        TransactionTemplate transaction = new TransactionTemplate(transactions);
        Span span = tracer.nextSpan().start();
        try (Tracer.SpanInScope ignored = tracer.withSpan(span)) {
            transaction.executeWithoutResult(tx -> service.enqueue("topic", "traced", tenant, Map.of()));
        } finally {
            span.end();
        }
        transaction.executeWithoutResult(tx -> service.enqueue("topic", "alone", tenant, Map.of()));
        KafkaTemplate<String, String> kafka = kafka();
        Map<String, ProducerRecord<String, String>> messages = new ConcurrentHashMap<>();
        when(kafka.send(anyRecord())).thenAnswer(call -> {
            ProducerRecord<String, String> message = call.getArgument(0);
            messages.put(message.key(), message);
            return CompletableFuture.completedFuture(null);
        });
        new OutboxRelay(mongo, kafka, clock, metrics).publishDue();

        assertThat(new String(messages.get("traced").headers().lastHeader("traceparent").value()))
                .isEqualTo("00-" + span.context().traceId() + "-" + span.context().spanId() + "-01");
        assertThat(messages.get("alone").headers().lastHeader("traceparent")).isNull();
    }

    @Test
    void twoRelaysAtOnceDontSendTheSameEventTwice() {
        mongo.insertAll(IntStream.range(0, 450).mapToObj(n -> event("e" + n)).toList());
        CompletableFuture.allOf(CompletableFuture.runAsync(relay()::publishDue), CompletableFuture.runAsync(relay()::publishDue)).join();
        relay().publishDue();

        assertThat(sent).hasSize(450).doesNotHaveDuplicates();
        assertThat(mongo.count(Query.query(Criteria.where("status").is("PUBLISHED")), OutboxEventDocument.class)).isEqualTo(450);
        assertThat(metrics.counter("exam.outbox.published").count()).isEqualTo(450);
    }

    @Test
    void oneRunStopsAfterItsLastBatchAndTheNextGoesOn() {
        int waiting = EVENTS_PER_RUN + 1;
        mongo.insertAll(IntStream.range(0, waiting).mapToObj(n -> event("e" + n)).toList());
        relay().publishDue();
        assertThat(sent).hasSize(EVENTS_PER_RUN);
        relay().publishDue();
        assertThat(sent).hasSize(waiting);
    }

    @Test
    void aFailedEventIsTriedAgainLaterAndGivenUpInTheEnd() {
        mongo.insert(event("e1"));
        OutboxRelay relay = relay();
        brokerIsUp = false;
        relay.publishDue();
        relay.publishDue();
        assertThat(stored("e1").getAttempts()).as("not again before its time").isEqualTo(1);

        clock.advance(Duration.ofMinutes(6));
        brokerIsUp = true;
        relay.publishDue();
        assertThat(stored("e1").getStatus()).isEqualTo("PUBLISHED");

        mongo.insert(event("e2"));
        brokerIsUp = false;
        for (int run = 0; run < 14; run++) {
            relay.publishDue();
            clock.advance(Duration.ofMinutes(6));
        }
        assertThat(stored("e2").getStatus()).isEqualTo("FAILED");
        assertThat(stored("e2").getAttempts()).isEqualTo(12);
        assertThat(metrics.get("exam.outbox.given.up").gauge().value()).isEqualTo(1);
        assertThat(metrics.get("exam.outbox.waiting").gauge().value()).isZero();
    }

    @Test
    void aLongOutageOfKafkaUsesUpNoTries() {
        mongo.insertAll(IntStream.range(0, 250).mapToObj(n -> event("e" + n)).toList());
        failure = new KafkaException("Send failed", new org.apache.kafka.common.errors.TimeoutException("no metadata"));
        brokerIsUp = false;
        OutboxRelay relay = relay();
        for (int run = 0; run < 14; run++) {
            asked.set(0);
            relay.publishDue();
            assertThat(asked.get()).as("one message is enough to see that a topic can't be reached").isEqualTo(1);
            clock.advance(Duration.ofMinutes(6));
        }
        assertThat(mongo.count(Query.query(Criteria.where("status").is("PENDING").and("attempts").is(0)), OutboxEventDocument.class))
                .isEqualTo(250);

        brokerIsUp = true;
        relay.publishDue();
        assertThat(sent).hasSize(250).doesNotHaveDuplicates();
    }

    @Test
    void aLoginThatKafkaRefusesUsesUpNoTries() {
        mongo.insert(event("e1"));
        failure = new KafkaException("Send failed", new SaslAuthenticationException("wrong password"));
        brokerIsUp = false;
        OutboxRelay relay = relay();
        for (int run = 0; run < 14; run++) {
            relay.publishDue();
            clock.advance(Duration.ofMinutes(6));
        }
        assertThat(stored("e1").getStatus()).isEqualTo("PENDING");
        assertThat(stored("e1").getAttempts()).isZero();

        brokerIsUp = true;
        relay.publishDue();
        assertThat(sent).containsExactly("e1");
    }

    @Test
    void aTopicThatCantBeReachedDoesntHoldUpTheOthers() {
        mongo.insert(event("lost"));
        mongo.insert(new OutboxEventDocument("e1", "other", "e1", tenant, "{}", null, clock.instant()));
        KafkaTemplate<String, String> kafka = kafka();
        when(kafka.send(anyRecord())).thenAnswer(call -> call.<ProducerRecord<String, String>>getArgument(0).topic().equals("other")
                ? CompletableFuture.completedFuture(null)
                : CompletableFuture.failedFuture(new java.util.concurrent.TimeoutException()));
        new OutboxRelay(mongo, kafka, clock, metrics).publishDue();
        assertThat(stored("e1").getStatus()).isEqualTo("PUBLISHED");
        assertThat(stored("lost").getStatus()).isEqualTo("PENDING");
        assertThat(stored("lost").getAttempts()).isZero();
    }

    @Test
    void anEventWhoseRelayDiedIsSentWhenTheLeaseEnds() throws InterruptedException {
        mongo.insert(event("e1"));
        KafkaTemplate<String, String> hanging = kafka();
        when(hanging.send(anyRecord())).thenReturn(new CompletableFuture<>());
        Thread dying = Thread.ofPlatform().start(new OutboxRelay(mongo, hanging, clock, new SimpleMeterRegistry())::publishDue);
        verify(hanging, timeout(10_000)).send(anyRecord());
        dying.interrupt();
        dying.join();

        relay().publishDue();
        assertThat(sent).as("still leased").isEmpty();
        clock.advance(Duration.ofSeconds(61));
        relay().publishDue();
        assertThat(sent).containsExactly("e1");
    }

    private OutboxRelay relay() {
        KafkaTemplate<String, String> kafka = kafka();
        when(kafka.send(anyRecord())).thenAnswer(call -> {
            asked.incrementAndGet();
            if (!brokerIsUp) throw failure;
            sent.add(call.<ProducerRecord<String, String>>getArgument(0).key());
            return CompletableFuture.completedFuture(null);
        });
        return new OutboxRelay(mongo, kafka, clock, metrics);
    }

    private static ProducerRecord<String, String> anyRecord() { return any(); }

    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> kafka() { return mock(KafkaTemplate.class); }

    private OutboxEventDocument event(String id) { return new OutboxEventDocument(id, "topic", id, tenant, "{}", null, clock.instant()); }

    private OutboxEventDocument stored(String id) { return mongo.findById(id, OutboxEventDocument.class); }
}
