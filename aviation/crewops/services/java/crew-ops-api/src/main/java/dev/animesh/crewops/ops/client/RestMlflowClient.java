// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import java.util.Map;

import org.springframework.http.MediaType;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import dev.animesh.crewops.ops.domain.UpstreamException;

/** MLflow REST: POST /api/2.0/mlflow/registered-models/alias {name, alias, version}. */
public class RestMlflowClient implements MlflowClient {

    private final RestClient http;

    public RestMlflowClient(RestClient.Builder builder, String baseUrl) {
        this.http = builder.baseUrl(baseUrl).build();
    }

    @Override
    public void setAlias(String name, String alias, String version) {
        try {
            http.post().uri("/api/2.0/mlflow/registered-models/alias")
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(Map.of("name", name, "alias", alias, "version", version))
                    .retrieve()
                    .toBodilessEntity();
        } catch (RestClientException e) {
            throw new UpstreamException("MLflow did not set alias " + alias + " on " + name + " v" + version, e);
        }
    }
}
