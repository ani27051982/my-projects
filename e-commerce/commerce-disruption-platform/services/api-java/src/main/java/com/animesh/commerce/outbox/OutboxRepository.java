// Author: Animesh Kumar Dubey
package com.animesh.commerce.outbox;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface OutboxRepository extends JpaRepository<OutboxEvent, UUID> {
    /**
     * Ids of due events, locked so that several replicas never pick the same one. A claim that ran out is
     * picked again. An event waits for the older ones with its topic and key, so they leave in order.
     */
    @Query(value = "SELECT d.id FROM commerce.outbox_event d WHERE d.status = 'PENDING' AND d.next_attempt_at <= :now "
            + "AND (d.claimed_until IS NULL OR d.claimed_until < :now) "
            + "AND NOT EXISTS (SELECT 1 FROM commerce.outbox_event e WHERE e.status = 'PENDING' AND e.topic = d.topic "
            + "AND e.event_key = d.event_key AND (e.created_at, e.id) < (d.created_at, d.id)) "
            + "ORDER BY d.next_attempt_at, d.created_at LIMIT :limit FOR UPDATE OF d SKIP LOCKED", nativeQuery = true)
    List<UUID> lockDue(@Param("now") Instant now, @Param("limit") int limit);

    @Modifying(clearAutomatically = true)
    @Query("UPDATE OutboxEvent e SET e.claimedUntil = :until WHERE e.id IN :ids")
    void claim(@Param("ids") List<UUID> ids, @Param("until") Instant until);

    @Modifying
    @Query("DELETE FROM OutboxEvent e WHERE e.status = com.animesh.commerce.outbox.OutboxEvent$Status.SENT "
            + "AND e.sentAt < :before")
    int deleteSentBefore(@Param("before") Instant before);

    @Query("SELECT MIN(e.createdAt) FROM OutboxEvent e "
            + "WHERE e.status = com.animesh.commerce.outbox.OutboxEvent$Status.PENDING")
    Instant oldestWaiting();

    List<OutboxEvent> findByAggregateIdOrderByCreatedAt(String aggregateId);
}
