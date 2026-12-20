// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface WebhookDeliveryRepository extends JpaRepository<WebhookDelivery, UUID> {
    /** Due deliveries, locked so that several API replicas never send the same one twice. */
    @Query(value = "SELECT * FROM payouts.webhook_delivery WHERE status = 'PENDING' AND next_attempt_at <= :now "
            + "ORDER BY next_attempt_at LIMIT :limit FOR UPDATE SKIP LOCKED", nativeQuery = true)
    List<WebhookDelivery> lockDue(@Param("now") Instant now, @Param("limit") int limit);

    List<WebhookDelivery> findByPayoutIdOrderByCreatedAt(UUID payoutId);
}
