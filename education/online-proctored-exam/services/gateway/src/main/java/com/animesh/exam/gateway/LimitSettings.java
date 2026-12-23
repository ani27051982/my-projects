// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.validation.annotation.Validated;

/** How much one person may send, per lane, on average and in a burst. */
@Validated
@ConfigurationProperties("gateway.limits")
record LimitSettings(@Valid @NotNull Limit answers, @Valid @NotNull Limit measurements, @Valid @NotNull Limit other,
        @Positive long maxPeople, @NotNull Duration forgetAfter) {

    record Limit(@Positive double perSecond, @Positive int burst) { }

    Limit of(Lane lane) {
        return switch (lane) {
            case ANSWERS -> answers;
            case MEASUREMENTS -> measurements;
            case OTHER -> other;
        };
    }
}
