// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.messaging;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.stream.Stream;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.RecoverableDataAccessException;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.kafka.KafkaException;
import org.springframework.kafka.core.KafkaOperations;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.transaction.TransactionSystemException;
import org.springframework.util.backoff.BackOff;
import org.springframework.util.backoff.ExponentialBackOff;
import org.springframework.util.backoff.FixedBackOff;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import tools.jackson.core.JacksonException;

import dev.animesh.crewops.common.events.EventJson;

/**
 * What a Kafka listener does with an event it could not handle:
 * <ul>
 *   <li>A store or service that is down: the event is tried again, first after a second and later every
 *       ten seconds, for as long as the outage lasts. The partition waits, nothing is skipped.</li>
 *   <li>An event that cannot be read: straight to {@code <topic>.dlq}.</li>
 *   <li>Anything else: three more tries, a second apart, then {@code <topic>.dlq}.</li>
 * </ul>
 * A dead letter has the same form as those of the Python services, {@code {"error", "topic", "value"}},
 * and is counted in crewops_events_total{outcome="dlq"}.
 */
public final class ConsumerErrors {

    public static final String DEAD_LETTERS = ".dlq";

    /** Spring's names for "the store did not answer"; its other data exceptions are about the data itself. */
    private static final List<Class<? extends Throwable>> STORE_AWAY = List.of(DataAccessResourceFailureException.class,
            TransientDataAccessException.class, RecoverableDataAccessException.class,
            CannotCreateTransactionException.class, TransactionSystemException.class);

    private static final long SEND_SECONDS = 10;

    private ConsumerErrors() {
    }

    /**
     * The error handler for every listener of one service; Spring Boot gives it to the listener containers.
     *
     * @param outages the service's own exceptions that mean "a service we call is down"
     * @param topics  what the service listens to: each one's count of dead letters starts at 0, because an alert on
     *                its increase does not see a counter that begins with the first dead letter
     */
    public static DefaultErrorHandler handler(KafkaOperations<String, String> kafka, MeterRegistry meters,
                                              String service, List<Class<? extends Throwable>> outages,
                                              String... topics) {
        return handler(kafka, meters, service, outages, Duration.ofSeconds(1), Duration.ofSeconds(10), topics);
    }

    static DefaultErrorHandler handler(KafkaOperations<String, String> kafka, MeterRegistry meters, String service,
                                       List<Class<? extends Throwable>> outages, Duration firstWait,
                                       Duration longestWait, String... topics) {
        ExponentialBackOff untilItIsBack = new ExponentialBackOff(firstWait.toMillis(), 2.0);
        untilItIsBack.setMaxInterval(longestWait.toMillis());
        for (String topic : topics) {
            deadLetters(meters, service, topic);
        }
        BackOff aFewTries = new FixedBackOff(firstWait.toMillis(), 3);
        DefaultErrorHandler handler = new DefaultErrorHandler((record, error) -> {
            deadLetter(kafka, record, error);
            deadLetters(meters, service, record.topic()).increment();
        }, aFewTries);
        handler.addNotRetryableExceptions(JacksonException.class);
        handler.setBackOffFunction((record, error) -> isOutage(error, outages) ? untilItIsBack : aFewTries);
        return handler;
    }

    private static Counter deadLetters(MeterRegistry meters, String service, String topic) {
        return meters.counter("crewops.events", "service", service, "topic", topic, "outcome", "dlq");
    }

    static boolean isOutage(Throwable error, List<Class<? extends Throwable>> outages) {
        List<Class<? extends Throwable>> known = Stream.concat(STORE_AWAY.stream(), outages.stream()).toList();
        return Stream.iterate(error, t -> t != null, Throwable::getCause)
                .anyMatch(t -> known.stream().anyMatch(c -> c.isInstance(t)));
    }

    /** A dead letter that cannot be written is an error itself: the event then stays where it is and is tried again. */
    static void deadLetter(KafkaOperations<String, String> kafka, ConsumerRecord<?, ?> record, Exception error) {
        Throwable root = error;
        while (root.getCause() != null) {
            root = root.getCause();
        }
        String letter = EventJson.write(Map.of("error", String.valueOf(root), "topic", record.topic(),
                "value", String.valueOf(record.value())));
        try {
            kafka.send(record.topic() + DEAD_LETTERS, (String) record.key(), letter).get(SEND_SECONDS, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new KafkaException("interrupted while writing a dead letter for " + record.topic(), e);
        } catch (ExecutionException | TimeoutException e) {
            throw new KafkaException("dead letter for " + record.topic() + " not written", e);
        }
    }
}
