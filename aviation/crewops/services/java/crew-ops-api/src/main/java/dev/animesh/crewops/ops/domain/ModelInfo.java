// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.time.Instant;

/**
 * The model version an MLflow alias points at.
 *
 * @param name      registered model name
 * @param alias     alias, for example champion
 * @param version   model version the alias points at
 * @param runId     MLflow run that produced the version, when known
 * @param source    LIVE when read from MLflow just now, LAST_KNOWN when MLflow was unavailable
 * @param asOf      when the information was read from (or written to) MLflow
 */
public record ModelInfo(String name, String alias, String version, String runId, Source source, Instant asOf) {

    public enum Source { LIVE, LAST_KNOWN }

    public ModelInfo asLastKnown() {
        return new ModelInfo(name, alias, version, runId, Source.LAST_KNOWN, asOf);
    }
}
