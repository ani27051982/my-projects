// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.awaitility.Awaitility.await;

import java.time.Clock;
import java.time.Duration;

import org.junit.jupiter.api.Test;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;

import dev.animesh.crewops.ops.domain.DegradedException;
import dev.animesh.crewops.ops.domain.ModelInfo;
import dev.animesh.crewops.ops.domain.UpstreamException;
import dev.animesh.crewops.ops.support.RecordingMlflow;

/** The MLflow breaker: last known model info while MLflow is down, back to live after recovery. */
class ModelRegistryTest {

    private final RecordingMlflow mlflow = new RecordingMlflow();
    private final CircuitBreaker breaker = CircuitBreaker.of("mlflow", CircuitBreakerConfig.custom()
            .slidingWindowSize(2).minimumNumberOfCalls(2).failureRateThreshold(50)
            .waitDurationInOpenState(Duration.ofMillis(200)).permittedNumberOfCallsInHalfOpenState(1)
            .automaticTransitionFromOpenToHalfOpenEnabled(true)
            .recordExceptions(UpstreamException.class).ignoreExceptions(DegradedException.class).build());
    private final ModelRegistry models = new ModelRegistry(mlflow, breaker, Clock.systemUTC());

    @Test
    void readsFallBackToTheLastKnownChampionAndRecover() {
        models.promote("delay-forecaster", "7");
        assertThat(models.champion("delay-forecaster")).extracting(ModelInfo::version, ModelInfo::source)
                .containsExactly("7", ModelInfo.Source.LIVE);

        mlflow.fail = true;
        assertThat(models.champion("delay-forecaster")).extracting(ModelInfo::version, ModelInfo::source)
                .containsExactly("7", ModelInfo.Source.LAST_KNOWN);
        models.champion("delay-forecaster");
        assertThat(breaker.getState()).isEqualTo(CircuitBreaker.State.OPEN);

        // Open: still answered from the last known info, and a promotion is refused rather than lost.
        assertThat(models.champion("delay-forecaster").source()).isEqualTo(ModelInfo.Source.LAST_KNOWN);
        assertThatThrownBy(() -> models.promote("delay-forecaster", "8")).isInstanceOf(DegradedException.class);
        assertThatThrownBy(() -> models.champion("never-seen")).isInstanceOf(DegradedException.class)
                .hasMessageContaining("no model info");

        mlflow.fail = false;
        await().atMost(Duration.ofSeconds(5)).until(() -> breaker.getState() == CircuitBreaker.State.HALF_OPEN);
        assertThat(models.champion("delay-forecaster").source()).isEqualTo(ModelInfo.Source.LIVE);
        assertThat(breaker.getState()).isEqualTo(CircuitBreaker.State.CLOSED);
    }

    @Test
    void aFailedPromotionIsAnUpstreamError() {
        mlflow.fail = true;
        assertThatThrownBy(() -> models.promote("m", "1")).isInstanceOf(UpstreamException.class)
                .isNotInstanceOf(DegradedException.class);
    }
}
