// Author: Animesh Kumar Dubey
package com.animesh.exam.review;

import java.util.List;
import org.springframework.data.mongodb.core.mapping.Field;

/** What the AI service sends. A request for a person to look, never a verdict. */
public record RiskSignal(
        @Field("signal_id") String signalId,
        @Field("attempt_id") String attemptId,
        @Field("model_version") String modelVersion,
        @Field("model_kind") String modelKind,
        double score,
        double threshold,
        @Field("requires_human_review") boolean requiresHumanReview,
        List<Reason> reasons,
        @Field("data_quality") List<Note> dataQuality,
        @Field("observed_seconds") double observedSeconds) {
    public record Reason(String feature, String label, double value, double contribution) { }
    public record Note(String code, String message) { }
}
