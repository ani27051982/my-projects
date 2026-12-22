// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import java.time.Instant;
import org.springframework.data.mongodb.core.mapping.Field;

/** The points given for one question, by the server for multiple choice or by an instructor. */
public record Mark(int points, @Field("marked_by") String markedBy, String comment,
        @Field("marker_id") String markerId, @Field("marked_at") Instant markedAt) {
    public static final String AUTO = "auto";
    public static final String INSTRUCTOR = "instructor";

    static Mark automatic(int points, Instant now) { return new Mark(points, AUTO, null, null, now); }
}
