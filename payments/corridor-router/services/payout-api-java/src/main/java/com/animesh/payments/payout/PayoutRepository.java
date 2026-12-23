// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import java.time.Instant;
import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface PayoutRepository extends JpaRepository<Payout, UUID> {
    Optional<Payout> findByMerchantIdAndIdempotencyKey(String merchantId, String idempotencyKey);

    List<Payout> findTop100ByStatusOrderByUpdatedAt(PayoutStatus status);

    List<Payout> findTop100ByStatusInAndUpdatedAtBeforeOrderByUpdatedAt(Collection<PayoutStatus> statuses,
            Instant before);

    long countByStatus(PayoutStatus status);

    long countByStatusInAndUpdatedAtBefore(Collection<PayoutStatus> statuses, Instant before);
}
