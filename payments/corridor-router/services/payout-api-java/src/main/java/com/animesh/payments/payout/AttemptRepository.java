// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface AttemptRepository extends JpaRepository<Attempt, UUID> {
    List<Attempt> findByPayoutIdOrderByAttemptNo(UUID payoutId);

    Optional<Attempt> findByPayoutIdAndAttemptNo(UUID payoutId, int attemptNo);

    /**
     * Marks an attempt as sent. Only one caller ever gets 1 back, and only that caller may send, so a
     * restart in the middle of a payment can never send it a second time.
     */
    @Modifying(clearAutomatically = true, flushAutomatically = true)
    @Query("UPDATE Attempt a SET a.status = com.animesh.payments.payout.AttemptStatus.SENT, a.updatedAt = :now "
            + "WHERE a.id = :id AND a.status = com.animesh.payments.payout.AttemptStatus.PREPARED")
    int markSent(@Param("id") UUID id, @Param("now") Instant now);
}
