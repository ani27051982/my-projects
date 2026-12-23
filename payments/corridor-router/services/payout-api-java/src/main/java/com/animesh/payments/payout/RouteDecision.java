// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Instant;
import java.util.UUID;

/**
 * One routing decision with the probability the policy gave every allowed route. Storing those
 * propensities is what makes unbiased offline evaluation of new policies possible.
 */
@Entity
@Table(name = "route_decision")
public class RouteDecision {
    @Id
    private UUID id;
    @Column(name = "payout_id")
    private UUID payoutId;
    @Column(name = "attempt_no")
    private int attemptNo;
    @Column(name = "policy_version")
    private String policyVersion;
    private String mode;
    @Column(name = "chosen_route")
    private String chosenRoute;
    private String propensities;
    private boolean explored;
    private String inputs;
    @Column(name = "created_at")
    private Instant createdAt;

    protected RouteDecision() {
    }

    public RouteDecision(UUID payoutId, int attemptNo, String policyVersion, String mode,
            String chosenRoute, String propensities, boolean explored, String inputs, Instant now) {
        this.id = UUID.randomUUID();
        this.payoutId = payoutId;
        this.attemptNo = attemptNo;
        this.policyVersion = policyVersion;
        this.mode = mode;
        this.chosenRoute = chosenRoute;
        this.propensities = propensities;
        this.explored = explored;
        this.inputs = inputs;
        this.createdAt = now;
    }

    public UUID getId() {
        return id;
    }

    public int getAttemptNo() {
        return attemptNo;
    }

    public String getPolicyVersion() {
        return policyVersion;
    }

    public String getMode() {
        return mode;
    }

    public String getChosenRoute() {
        return chosenRoute;
    }

    public String getPropensities() {
        return propensities;
    }

    public boolean isExplored() {
        return explored;
    }
}
