// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface AttemptRepository extends JpaRepository<Attempt, UUID> {
    List<Attempt> findByPayoutIdOrderByAttemptNo(UUID payoutId);
}
