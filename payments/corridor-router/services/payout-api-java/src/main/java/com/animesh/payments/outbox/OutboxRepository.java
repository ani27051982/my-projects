// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface OutboxRepository extends JpaRepository<OutboxEvent, UUID> {
    /**
     * Ids of due events of one channel, locked so that several replicas never pick the same one. A
     * claim that ran out belongs to a replica that stopped, and its event is picked again.
     */
    @Query(value = "SELECT id FROM payouts.outbox_event WHERE status = 'PENDING' AND channel = :channel "
            + "AND next_attempt_at <= :now AND (claimed_until IS NULL OR claimed_until < :now) "
            + "ORDER BY next_attempt_at, created_at LIMIT :limit FOR UPDATE SKIP LOCKED", nativeQuery = true)
    List<UUID> lockDue(@Param("channel") String channel, @Param("now") Instant now, @Param("limit") int limit);

    @Modifying(clearAutomatically = true)
    @Query("UPDATE OutboxEvent e SET e.claimedUntil = :until WHERE e.id IN :ids")
    void claim(@Param("ids") List<UUID> ids, @Param("until") Instant until);

    @Modifying
    @Query("DELETE FROM OutboxEvent e WHERE e.status = com.animesh.payments.outbox.OutboxEvent$Status.SENT "
            + "AND e.sentAt < :before")
    int deleteSentBefore(@Param("before") Instant before);

    @Query("SELECT MIN(e.createdAt) FROM OutboxEvent e WHERE e.channel = :channel "
            + "AND e.status = com.animesh.payments.outbox.OutboxEvent$Status.PENDING")
    Instant oldestWaiting(@Param("channel") OutboxEvent.Channel channel);

    long countByStatus(OutboxEvent.Status status);

    List<OutboxEvent> findByAggregateIdOrderByCreatedAt(UUID aggregateId);
}
