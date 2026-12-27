// Author: Animesh Kumar Dubey
package com.animesh.exam.outbox;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.errors.AuthenticationException;
import org.apache.kafka.common.errors.RetriableException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/**
 * Sends stored events to Kafka, at least once. Each run empties the queue in batches. Several copies
 * of the service can run at once: a lease keeps them off each other's events, and an event whose relay
 * died becomes free again when its lease ends.
 */
@Component
public class OutboxRelay {
    static final int BATCH_SIZE = 100;
    static final int MAX_BATCHES_PER_RUN = 50;
    static final int MAX_ATTEMPTS = 12;
    private static final Duration LEASE = Duration.ofSeconds(60);
    private static final Duration OUTAGE_PAUSE = Duration.ofSeconds(30);
    private static final long SEND_TIMEOUT_SECONDS = 15;
    private static final Logger log = LoggerFactory.getLogger(OutboxRelay.class);

    private final MongoTemplate mongo;
    private final KafkaTemplate<String, String> kafka;
    private final Clock clock;
    private final Counter published;
    private final Counter failed;

    public OutboxRelay(MongoTemplate mongo, KafkaTemplate<String, String> kafka, Clock clock, MeterRegistry metrics) {
        this.mongo = mongo;
        this.kafka = kafka;
        this.clock = clock;
        this.published = metrics.counter("exam.outbox.published");
        this.failed = metrics.counter("exam.outbox.send.failures");
        Gauge.builder("exam.outbox.waiting", this, relay -> relay.count(OutboxEventDocument.PENDING, OutboxEventDocument.PUBLISHING)).register(metrics);
        Gauge.builder("exam.outbox.given.up", this, relay -> relay.count(OutboxEventDocument.FAILED)).register(metrics);
    }

    @Scheduled(fixedDelayString = "${outbox.poll-delay:500}")
    public void publishDue() {
        for (int batch = 0; batch < MAX_BATCHES_PER_RUN; batch++) {
            if (publishBatch() == 0 || Thread.currentThread().isInterrupted()) return;
        }
    }

    /**
     * Claims up to a batch, sends it at once, then waits for the broker. Returns how many were claimed, or 0
     * when Kafka couldn't be reached for any of them, so that this run ends.
     */
    int publishBatch() {
        List<OutboxEventDocument> claimed = claimDue();
        List<Sending> batch = new ArrayList<>();
        Set<String> outOfReach = new HashSet<>();
        List<String> waiting = new ArrayList<>();
        for (OutboxEventDocument event : claimed) {
            if (outOfReach.contains(event.getTopic())) {
                waiting.add(event.getId());
                continue;
            }
            CompletableFuture<?> result = send(event);
            // Looking for a topic in vain takes seconds, so one event is enough to find out.
            if (result.isCompletedExceptionally() && isOutage(result.exceptionNow())) outOfReach.add(event.getTopic());
            batch.add(new Sending(event, result));
        }
        List<String> sent = new ArrayList<>();
        for (Sending sending : batch) {
            try {
                sending.result().get(SEND_TIMEOUT_SECONDS, TimeUnit.SECONDS);
                sent.add(sending.event().getId());
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                break; // the leases end by themselves
            } catch (Exception error) {
                if (isOutage(error)) waiting.add(sending.event().getId());
                else scheduleRetry(sending.event(), error);
            }
        }
        if (!sent.isEmpty()) markPublished(sent);
        if (!waiting.isEmpty()) waitForKafka(waiting);
        return waiting.size() == claimed.size() ? 0 : claimed.size();
    }

    /** Kafka can't be reached, or it refuses our login. That says nothing about the event, so it uses up no try. */
    private static boolean isOutage(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof RetriableException || cause instanceof TimeoutException
                    || cause instanceof AuthenticationException) return true;
        }
        return false;
    }

    /**
     * Marks up to a batch of due events with a token of this run, then reads back what it got. Another
     * relay that picked the same events at the same moment finds them taken, because their time moved on.
     */
    private List<OutboxEventDocument> claimDue() {
        Instant now = clock.instant();
        Criteria due = Criteria.where("status").in(OutboxEventDocument.PENDING, OutboxEventDocument.PUBLISHING)
                .and("nextAttemptAt").lte(now);
        List<String> ids = mongo.find(Query.query(due).with(Sort.by("nextAttemptAt")).limit(BATCH_SIZE),
                OutboxEventDocument.class).stream().map(OutboxEventDocument::getId).toList();
        if (ids.isEmpty()) return List.of();

        String claim = UUID.randomUUID().toString();
        mongo.updateMulti(Query.query(new Criteria().andOperator(Criteria.where("id").in(ids), due)),
                new Update().set("status", OutboxEventDocument.PUBLISHING).set("claimedBy", claim)
                        .set("nextAttemptAt", now.plus(LEASE)).inc("attempts", 1), OutboxEventDocument.class);
        return mongo.find(Query.query(Criteria.where("id").in(ids).and("claimedBy").is(claim)).with(Sort.by("createdAt")),
                OutboxEventDocument.class);
    }

    private CompletableFuture<?> send(OutboxEventDocument event) {
        try {
            ProducerRecord<String, String> message =
                    new ProducerRecord<>(event.getTopic(), event.getAggregateId(), event.getPayload());
            if (event.getTraceParent() != null) {
                message.headers().add("traceparent", event.getTraceParent().getBytes(StandardCharsets.US_ASCII));
            }
            return kafka.send(message);
        } catch (RuntimeException error) {
            return CompletableFuture.failedFuture(error);
        }
    }

    private void markPublished(List<String> ids) {
        mongo.updateMulti(Query.query(Criteria.where("id").in(ids)),
                new Update().set("status", OutboxEventDocument.PUBLISHED).set("publishedAt", clock.instant()).unset("claimedBy"),
                OutboxEventDocument.class);
        published.increment(ids.size());
    }

    private void waitForKafka(List<String> ids) {
        mongo.updateMulti(Query.query(Criteria.where("id").in(ids)),
                new Update().set("status", OutboxEventDocument.PENDING).set("nextAttemptAt", clock.instant().plus(OUTAGE_PAUSE))
                        .inc("attempts", -1).unset("claimedBy"),
                OutboxEventDocument.class);
        failed.increment(ids.size());
        log.warn("kafka can't be reached or refuses the login, events wait events={}", ids.size());
    }

    private void scheduleRetry(OutboxEventDocument event, Exception error) {
        boolean giveUp = event.getAttempts() >= MAX_ATTEMPTS;
        long delaySeconds = Math.min(300, 1L << Math.min(8, event.getAttempts()));
        mongo.updateFirst(Query.query(Criteria.where("id").is(event.getId())),
                new Update().set("status", giveUp ? OutboxEventDocument.FAILED : OutboxEventDocument.PENDING)
                        .set("nextAttemptAt", clock.instant().plusSeconds(delaySeconds))
                        .set("lastError", error.getClass().getSimpleName()).unset("claimedBy"),
                OutboxEventDocument.class);
        failed.increment();
        // The payload is left out on purpose: it can hold student data.
        log.warn("event was not sent topic={} eventId={} attempt={} givenUp={} errorType={}", event.getTopic(),
                event.getId(), event.getAttempts(), giveUp, error.getClass().getSimpleName());
    }

    private double count(Object... statuses) {
        return mongo.count(Query.query(Criteria.where("status").in(statuses)), OutboxEventDocument.class);
    }

    private record Sending(OutboxEventDocument event, CompletableFuture<?> result) { }
}
