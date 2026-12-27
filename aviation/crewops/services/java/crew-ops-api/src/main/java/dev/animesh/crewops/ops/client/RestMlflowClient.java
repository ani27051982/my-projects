// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import java.time.Clock;
import java.util.Map;

import org.springframework.http.MediaType;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

import dev.animesh.crewops.ops.domain.ModelInfo;
import dev.animesh.crewops.ops.domain.UnprocessableException;
import dev.animesh.crewops.ops.domain.UpstreamException;

/**
 * MLflow REST: POST /api/2.0/mlflow/registered-models/alias {name, alias, version} and
 * GET /api/2.0/mlflow/registered-models/alias?name=&alias=.
 */
public class RestMlflowClient implements MlflowClient {

    @JsonIgnoreProperties(ignoreUnknown = true)
    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    record AliasBody(ModelVersionBody modelVersion) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    @JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
    record ModelVersionBody(String name, String version, String runId) {
    }

    private final RestClient http;
    private final Clock clock;

    public RestMlflowClient(RestClient.Builder builder, String baseUrl) {
        this(builder, baseUrl, Clock.systemUTC());
    }

    public RestMlflowClient(RestClient.Builder builder, String baseUrl, Clock clock) {
        this.http = builder.baseUrl(baseUrl).build();
        this.clock = clock;
    }

    @Override
    public void setAlias(String name, String alias, String version) {
        try {
            http.post().uri("/api/2.0/mlflow/registered-models/alias")
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(Map.of("name", name, "alias", alias, "version", version))
                    .retrieve()
                    .toBodilessEntity();
        } catch (HttpClientErrorException.NotFound | HttpClientErrorException.BadRequest e) {
            throw new UnprocessableException("MLflow has no version " + version + " of " + name + " to promote ("
                    + e.getStatusCode().value() + ")");
        } catch (RestClientException e) {
            throw new UpstreamException("MLflow did not set alias " + alias + " on " + name + " v" + version, e);
        }
    }

    @Override
    public ModelInfo getAlias(String name, String alias) {
        try {
            AliasBody body = http.get()
                    .uri(u -> u.path("/api/2.0/mlflow/registered-models/alias")
                            .queryParam("name", name).queryParam("alias", alias).build())
                    .retrieve()
                    .body(AliasBody.class);
            if (body == null || body.modelVersion() == null) {
                throw new UpstreamException("MLflow returned no model version for " + name + "@" + alias);
            }
            return new ModelInfo(name, alias, body.modelVersion().version(), body.modelVersion().runId(),
                    ModelInfo.Source.LIVE, clock.instant());
        } catch (RestClientException e) {
            throw new UpstreamException("MLflow did not answer for " + name + "@" + alias, e);
        }
    }
}
