// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;

import dev.animesh.crewops.ops.client.MlflowClient;
import dev.animesh.crewops.ops.domain.DegradedException;
import dev.animesh.crewops.ops.domain.ModelInfo;
import dev.animesh.crewops.ops.domain.UpstreamException;

/**
 * MLflow behind a circuit breaker. Reading the champion falls back to the last model info this
 * replica saw (marked LAST_KNOWN) when MLflow fails or the breaker is open. Promotions are writes,
 * so they never fall back: they fail (503 when the breaker is open) and the approval rolls back.
 * The last known info lives in memory and is refreshed by every successful read or promotion.
 */
public class ModelRegistry {

    public static final String CHAMPION = "champion";
    private static final Logger log = LoggerFactory.getLogger(ModelRegistry.class);

    private final MlflowClient mlflow;
    private final CircuitBreaker breaker;
    private final Clock clock;
    private final Map<String, ModelInfo> lastKnown = new ConcurrentHashMap<>();

    public ModelRegistry(MlflowClient mlflow, CircuitBreaker breaker, Clock clock) {
        this.mlflow = mlflow;
        this.breaker = breaker;
        this.clock = clock;
    }

    public ModelInfo champion(String name) {
        try {
            ModelInfo live = breaker.executeSupplier(() -> mlflow.getAlias(name, CHAMPION));
            lastKnown.put(name, live);
            return live;
        } catch (CallNotPermittedException | UpstreamException e) {
            log.warn("MLflow unavailable for {}@{}; answering with the last known info: {}", name, CHAMPION,
                    e.getMessage());
            return Optional.ofNullable(lastKnown.get(name)).map(ModelInfo::asLastKnown)
                    .orElseThrow(() -> new DegradedException("MLflow is unavailable and no model info is known yet for "
                            + name, e));
        }
    }

    public void promote(String name, String version) {
        try {
            breaker.executeRunnable(() -> mlflow.setAlias(name, CHAMPION, version));
        } catch (CallNotPermittedException e) {
            throw new DegradedException("MLflow is unavailable (circuit open); the promotion was not made", e);
        }
        lastKnown.put(name, new ModelInfo(name, CHAMPION, version, null, ModelInfo.Source.LIVE, clock.instant()));
    }
}
