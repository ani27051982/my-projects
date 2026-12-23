// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import dev.animesh.crewops.ops.domain.ModelInfo;

/** The part of the MLflow model registry crew-ops-api uses. */
public interface MlflowClient {

    /** Points {@code alias} of registered model {@code name} at {@code version}. */
    void setAlias(String name, String alias, String version);

    /** The version {@code alias} of registered model {@code name} points at (source LIVE). */
    ModelInfo getAlias(String name, String alias);
}
