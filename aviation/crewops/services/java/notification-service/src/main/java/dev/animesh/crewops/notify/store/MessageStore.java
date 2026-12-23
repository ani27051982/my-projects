// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.store;

import static org.springframework.data.mongodb.core.query.Criteria.where;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.FindAndModifyOptions;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.index.Index;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Repository;

import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageStatus;

/** MongoDB access for crew_messages. */
@Repository
public class MessageStore implements SmartInitializingSingleton {

    private final MongoTemplate mongo;

    public MessageStore(MongoTemplate mongo) {
        this.mongo = mongo;
    }

    /** Unique (option_id, crew_id) makes the consumer idempotent; the others serve the pollers. */
    @Override
    public void afterSingletonsInstantiated() {
        var indexes = mongo.indexOps(CrewMessage.class);
        indexes.createIndex(new Index().on("option_id", Sort.Direction.ASC).on("crew_id", Sort.Direction.ASC)
                .unique().named("option_crew_unique"));
        indexes.createIndex(new Index().on("message_id", Sort.Direction.ASC).unique().named("message_id_unique"));
        indexes.createIndex(new Index().on("status", Sort.Direction.ASC).on("next_attempt_at", Sort.Direction.ASC)
                .named("status_next_attempt"));
        indexes.createIndex(new Index().on("crew_id", Sort.Direction.ASC).on("created_at", Sort.Direction.DESC)
                .named("crew_created"));
    }

    /** Inserts the message unless one already exists for its (option_id, crew_id). */
    public boolean insertIfAbsent(CrewMessage message) {
        try {
            mongo.insert(message);
            return true;
        } catch (DuplicateKeyException e) {
            return false;
        }
    }

    /** Claims the oldest due PENDING message by pushing its next_attempt_at out by the lease. */
    public Optional<CrewMessage> claimDue(Instant now, Instant leaseUntil) {
        Query due = new Query(where("status").is(MessageStatus.PENDING).and("next_attempt_at").lte(now))
                .with(Sort.by("next_attempt_at"));
        return Optional.ofNullable(mongo.findAndModify(due, new Update().set("next_attempt_at", leaseUntil),
                FindAndModifyOptions.options().returnNew(true), CrewMessage.class));
    }

    public void markSent(String messageId, int attempts, Instant sentAt) {
        mongo.updateFirst(byMessageId(messageId),
                new Update().set("status", MessageStatus.SENT).set("attempts", attempts).set("sent_at", sentAt)
                        .unset("next_attempt_at"),
                CrewMessage.class);
    }

    public void markFailed(String messageId, int attempts, MessageStatus status, Instant nextAttemptAt) {
        Update update = new Update().set("status", status).set("attempts", attempts);
        if (nextAttemptAt == null) {
            update.unset("next_attempt_at");
        } else {
            update.set("next_attempt_at", nextAttemptAt);
        }
        mongo.updateFirst(byMessageId(messageId), update, CrewMessage.class);
    }

    public Optional<CrewMessage> find(String messageId) {
        return Optional.ofNullable(mongo.findOne(byMessageId(messageId), CrewMessage.class));
    }

    /** SENT -> ACKED atomically; empty when the message is not SENT. */
    public Optional<CrewMessage> ackIfSent(String messageId, Instant now) {
        Query sent = new Query(where("message_id").is(messageId).and("status").is(MessageStatus.SENT));
        return Optional.ofNullable(mongo.findAndModify(sent,
                new Update().set("status", MessageStatus.ACKED).set("acked_at", now),
                FindAndModifyOptions.options().returnNew(true), CrewMessage.class));
    }

    public List<CrewMessage> byCrew(String crewId) {
        return mongo.find(new Query(where("crew_id").is(crewId)).with(Sort.by(Sort.Direction.DESC, "created_at")),
                CrewMessage.class);
    }

    /** Flags SENT, unacknowledged messages sent at or before the cutoff; returns how many were newly flagged. */
    public long escalateOverdue(Instant cutoff) {
        Query overdue = new Query(where("status").is(MessageStatus.SENT).and("escalated").ne(true)
                .and("sent_at").lte(cutoff));
        return mongo.updateMulti(overdue, new Update().set("escalated", true), CrewMessage.class).getModifiedCount();
    }

    /** Escalated messages still waiting for an acknowledgement. */
    public long countEscalatedOpen() {
        return mongo.count(new Query(where("status").is(MessageStatus.SENT).and("escalated").is(true)), CrewMessage.class);
    }

    private static Query byMessageId(String messageId) {
        return new Query(where("message_id").is(messageId));
    }
}
