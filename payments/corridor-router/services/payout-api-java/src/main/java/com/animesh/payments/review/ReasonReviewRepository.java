// Author: Animesh Kumar Dubey
package com.animesh.payments.review;

import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;

public interface ReasonReviewRepository extends JpaRepository<ReasonReview, UUID> {
    List<ReasonReview> findTop100ByStatusOrderByCreatedAt(String status);
}
