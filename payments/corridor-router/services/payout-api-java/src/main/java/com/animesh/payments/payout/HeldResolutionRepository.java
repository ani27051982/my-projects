// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface HeldResolutionRepository extends JpaRepository<HeldResolution, UUID> {
}
