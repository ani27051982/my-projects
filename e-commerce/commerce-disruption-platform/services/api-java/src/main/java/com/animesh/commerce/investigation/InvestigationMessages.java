// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.util.Map;
import tools.jackson.databind.JsonNode;

/** Version 1 of the messages between this service and the investigation workers. */
public final class InvestigationMessages {
    public static final String REQUESTS = "commerce.investigation-requests";
    public static final String PROGRESS = "commerce.investigation-progress";
    public static final String RESULTS = "commerce.investigation-results";

    private InvestigationMessages() {
    }

    /** The key on the topic is the case id. {@code request} is in the agents' own format. */
    public record Request(int schemaVersion, String investigationId, String tenantId, String deadline,
                          Map<String, Object> request) { }

    /** One step. {@code seq} starts at 1 and is the same when a restarted worker sends the step again. */
    public record Progress(@NotNull @Min(1) @Max(1) Integer schemaVersion, @NotBlank String investigationId,
                           @NotNull @Min(1) Integer seq, @NotBlank @Size(max = 40) String agent,
                           @NotBlank @Size(max = 20) String kind, @NotBlank @Size(max = 2000) String text) { }

    /** The end of a run. FAILED carries an error code, the other two carry the analysis. */
    public record Result(@NotNull @Min(1) @Max(1) Integer schemaVersion, @NotBlank String investigationId,
                         @NotBlank @Pattern(regexp = "DONE|INSUFFICIENT|FAILED") String status, JsonNode analysis,
                         @Min(0) int modelCalls, @Size(max = 80) String errorCode) { }
}
