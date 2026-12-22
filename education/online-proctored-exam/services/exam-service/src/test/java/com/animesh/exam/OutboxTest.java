// Author: Animesh Kumar Dubey
package com.animesh.exam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.timeout;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.exam.outbox.OutboxEventDocument;
import com.animesh.exam.outbox.OutboxRelay;
import com.animesh.exam.outbox.OutboxService;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.stream.IntStream;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.IllegalTransactionStateException;

/** The relay with a broker that this test controls. The service's own relay sleeps here. */
@TestPropertySource(properties = {"outbox.poll-delay=86400000", "spring.data.mongodb.database=outbox_test"})
class OutboxTest extends IntegrationTest {
    @Autowired OutboxService service;
    private final ConcurrentLinkedQueue<String> sent = new ConcurrentLinkedQueue<>();
    private final SimpleMeterRegistry metrics = new SimpleMeterRegistry();
    private volatile boolean brokerIsUp = true;

    @BeforeEach
    void emptyOutbox() { mongo.remove(new Query(), OutboxEventDocument.class); }

    @Test
    void anEventNeedsTheTransactionOfTheChangeItReports() {
        assertThatThrownBy(() -> service.enqueue("topic", "a", tenant, Map.of())).isInstanceOf(IllegalTransactionStateException.class);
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
    void anEventWhoseRelayDiedIsSentWhenTheLeaseEnds() throws InterruptedException {
        mongo.insert(event("e1"));
        KafkaTemplate<String, String> hanging = kafka();
        when(hanging.send(anyString(), anyString(), anyString())).thenReturn(new CompletableFuture<>());
        Thread dying = Thread.ofPlatform().start(new OutboxRelay(mongo, hanging, clock, new SimpleMeterRegistry())::publishDue);
        verify(hanging, timeout(10_000)).send(anyString(), anyString(), anyString());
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
        when(kafka.send(anyString(), anyString(), anyString())).thenAnswer(call -> {
            if (!brokerIsUp) throw new IllegalStateException("broker is down");
            sent.add(call.getArgument(1));
            return CompletableFuture.completedFuture(null);
        });
        return new OutboxRelay(mongo, kafka, clock, metrics);
    }

    @SuppressWarnings("unchecked")
    private static KafkaTemplate<String, String> kafka() { return mock(KafkaTemplate.class); }

    private OutboxEventDocument event(String id) { return new OutboxEventDocument(id, "topic", id, tenant, "{}", clock.instant()); }

    private OutboxEventDocument stored(String id) { return mongo.findById(id, OutboxEventDocument.class); }
}
