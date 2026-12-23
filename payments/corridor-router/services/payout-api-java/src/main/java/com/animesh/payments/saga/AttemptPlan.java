// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

/** The prepared attempt, or the reason why there is none. */
public record AttemptPlan(String attemptId, String partner, String whyNot) {
    static AttemptPlan none(String whyNot) {
        return new AttemptPlan(null, null, whyNot);
    }
}
