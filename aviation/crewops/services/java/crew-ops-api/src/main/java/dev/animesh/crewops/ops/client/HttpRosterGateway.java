// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import java.util.List;

import org.springframework.http.MediaType;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.security.ServiceTokenFilter;
import dev.animesh.crewops.ops.domain.RosterViolation;
import dev.animesh.crewops.ops.domain.UpstreamException;

/** Calls roster-service over HTTP with the shared service token. */
public class HttpRosterGateway implements RosterGateway {

    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    record VersionBody(long version) {
    }

    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    @JsonInclude(JsonInclude.Include.NON_NULL)
    record ApplyBody(String optionId, String scenarioId, long expectedVersion, String approvedBy,
                     List<Change> changes) {
    }

    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    record ResultBody(Boolean applied, Long rosterVersion, Long currentVersion, List<ViolationBody> violations) {
    }

    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    record ViolationBody(String crewId, String code, String detail) {
    }

    private final RestClient http;

    public HttpRosterGateway(RestClient.Builder builder, String baseUrl, String serviceToken) {
        RestClient.Builder b = builder.baseUrl(baseUrl);
        if (serviceToken != null && !serviceToken.isBlank()) {
            b = b.defaultHeader(ServiceTokenFilter.HEADER, serviceToken);
        }
        this.http = b.build();
    }

    @Override
    public long currentVersion() {
        try {
            VersionBody body = http.get().uri("/rosters/version").retrieve().body(VersionBody.class);
            if (body == null) {
                throw new UpstreamException("roster-service returned no version");
            }
            return body.version();
        } catch (RestClientException e) {
            throw new UpstreamException("roster-service unavailable", e);
        }
    }

    @Override
    public ApplyResponse apply(ApplyCommand c) {
        ApplyBody body = new ApplyBody(c.optionId(), c.scenarioId(), c.expectedVersion(), c.approvedBy(), c.changes());
        try {
            return http.post().uri("/rosters/apply").contentType(MediaType.APPLICATION_JSON).body(body)
                    .exchange((request, response) -> {
                        int status = response.getStatusCode().value();
                        return switch (status) {
                            case 200 -> new ApplyResponse.Applied(result(response.bodyTo(ResultBody.class)).rosterVersion());
                            case 409 -> new ApplyResponse.VersionMoved(result(response.bodyTo(ResultBody.class)).currentVersion());
                            case 422 -> new ApplyResponse.GuardFailed(result(response.bodyTo(ResultBody.class))
                                    .violations().stream()
                                    .map(v -> new RosterViolation(v.crewId(), v.code(), v.detail())).toList());
                            default -> throw new UpstreamException("roster-service answered " + status);
                        };
                    });
        } catch (RestClientException e) {
            throw new UpstreamException("roster-service unavailable", e);
        }
    }

    private static ResultBody result(ResultBody body) {
        if (body == null) {
            throw new UpstreamException("roster-service returned no body");
        }
        return body;
    }
}
