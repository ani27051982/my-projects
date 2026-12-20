// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import java.util.Optional;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface PayoutRepository extends JpaRepository<Payout, UUID> {
    Optional<Payout> findByMerchantIdAndIdempotencyKey(String merchantId, String idempotencyKey);
}
