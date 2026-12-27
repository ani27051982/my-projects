// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.messaging;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.lang.reflect.Proxy;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;

import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.kafka.KafkaException;
import org.springframework.kafka.core.KafkaOperations;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.kafka.listener.ListenerExecutionFailedException;
import org.springframework.kafka.listener.MessageListenerContainer;
import org.springframework.transaction.CannotCreateTransactionException;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.common.events.EventJson;

class ConsumerErrorsTest {

    private static final ConsumerRecord<String, String> RECORD = new ConsumerRecord<>("rules.changed.v1", 0, 7, "k", "{oops");

    private final List<String[]> sent = new ArrayList<>();
    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();
    private CompletableFuture<Object> answer = CompletableFuture.completedFuture(null);

    private final DefaultErrorHandler handler = ConsumerErrors.handler(kafka(), meters, "roster-service",
            List.of(IllegalMonitorStateException.class), Duration.ofMillis(1), Duration.ofMillis(2), "rules.changed.v1");

    @AfterEach
    void clearTheFlag() {
        Thread.interrupted();
    }

    @Test
    void anUnreadableEventIsDeadLetteredAtOnceWithItsError() {
        assertThat(handled(unreadable())).isTrue();

        assertThat(sent).singleElement().satisfies(s -> {
            assertThat(s[0]).isEqualTo("rules.changed.v1.dlq");
            assertThat(s[1]).isEqualTo("k");
            var letter = EventJson.mapper().readTree(s[2]);
            assertThat(letter.get("topic").asString()).isEqualTo("rules.changed.v1");
            assertThat(letter.get("value").asString()).isEqualTo("{oops");
            assertThat(letter.get("error").asString()).contains("StreamReadException");
        });
        assertThat(meters.counter("crewops.events", "service", "roster-service", "topic", "rules.changed.v1",
                "outcome", "dlq").count()).isEqualTo(1);
    }

    @Test
    void anEventIsNeverSkippedWhileAStoreOrAServiceIsAway() {
        for (int i = 0; i < 50; i++) {
            assertThat(handled(new DataAccessResourceFailureException("connection refused"))).isFalse();
            assertThat(handled(new CannotCreateTransactionException("pool timeout"))).isFalse();
            assertThat(handled(new IllegalStateException(new IllegalMonitorStateException("breaker open")))).isFalse();
        }
        assertThat(sent).isEmpty();
    }

    @Test
    void anyOtherFailureGetsThreeMoreTries() {
        Exception broken = new DataIntegrityViolationException("no such scenario");
        assertThat(List.of(handled(broken), handled(broken), handled(broken))).containsOnly(false);
        assertThat(handled(broken)).isTrue();
        assertThat(sent).hasSize(1);
    }

    @Test
    void aDeadLetterThatCannotBeWrittenKeepsTheEvent() {
        answer = CompletableFuture.failedFuture(new IllegalStateException("broker away"));
        assertThat(handled(unreadable())).isFalse();
        assertThat(meters.get("crewops.events").counter().count()).isZero();

        answer = new CompletableFuture<>();
        Thread.currentThread().interrupt();
        assertThatThrownBy(() -> ConsumerErrors.deadLetter(kafka(), RECORD, unreadable()))
                .isInstanceOf(KafkaException.class).hasMessageContaining("interrupted");
        assertThat(Thread.currentThread().isInterrupted()).isTrue();
    }

    /** An alert on an increase never sees a counter whose first value is already 1. */
    @Test
    void everyTopicHasItsCounterAtZeroBeforeTheFirstDeadLetter() {
        ConsumerErrors.handler(kafka(), meters, "crew-ops-api", List.of(), "risk.items.v1", "briefing.ready.v1");
        for (String topic : List.of("risk.items.v1", "briefing.ready.v1")) {
            assertThat(meters.get("crewops.events").tags("service", "crew-ops-api", "topic", topic, "outcome", "dlq")
                    .counter().count()).isZero();
        }
    }

    @Test
    void theServicesUseItWithTheirOwnNameAndOutages() {
        DefaultErrorHandler used = ConsumerErrors.handler(kafka(), meters, "crew-ops-api", List.of());
        assertThat(used.handleOne(unreadable(), RECORD, stub(Consumer.class), stub(MessageListenerContainer.class))).isTrue();
        assertThat(meters.counter("crewops.events", "service", "crew-ops-api", "topic", "rules.changed.v1",
                "outcome", "dlq").count()).isEqualTo(1);
    }

    private static Exception unreadable() {
        try {
            EventJson.mapper().readTree("{oops");
            throw new AssertionError("readable");
        } catch (RuntimeException e) {
            return e;
        }
    }

    /** One delivery that failed: true when the handler is done with the event. */
    private boolean handled(Exception error) {
        Consumer<?, ?> consumer = stub(Consumer.class);
        MessageListenerContainer container = stub(MessageListenerContainer.class);
        return handler.handleOne(new ListenerExecutionFailedException("listener failed", error), RECORD, consumer, container);
    }

    @SuppressWarnings("unchecked")
    private KafkaOperations<String, String> kafka() {
        return (KafkaOperations<String, String>) Proxy.newProxyInstance(getClass().getClassLoader(),
                new Class<?>[] {KafkaOperations.class}, (proxy, method, args) -> {
                    sent.add(new String[] {(String) args[0], (String) args[1], (String) args[2]});
                    return answer;
                });
    }

    @SuppressWarnings("unchecked")
    private static <T> T stub(Class<T> type) {
        return (T) Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[] {type},
                (proxy, method, args) -> method.getReturnType() == boolean.class ? true : null);
    }
}
