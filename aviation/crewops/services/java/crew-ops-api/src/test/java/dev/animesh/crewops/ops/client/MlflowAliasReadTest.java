// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.ops.domain.ModelInfo;
import dev.animesh.crewops.ops.domain.UpstreamException;

class MlflowAliasReadTest {

    private final RestClient.Builder builder = RestClient.builder();
    private final MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();

    @Test
    void readsTheVersionAnAliasPointsAt() {
        server.expect(requestTo("http://mlflow/api/2.0/mlflow/registered-models/alias?name=delay-forecaster&alias=champion"))
                .andExpect(method(HttpMethod.GET))
                .andRespond(withSuccess("""
                        {"model_version": {"name": "delay-forecaster", "version": "7", "run_id": "r-1",
                         "current_stage": "None", "aliases": ["champion"]}}""", MediaType.APPLICATION_JSON));
        ModelInfo info = new RestMlflowClient(builder, "http://mlflow").getAlias("delay-forecaster", "champion");
        assertThat(info).extracting(ModelInfo::version, ModelInfo::runId, ModelInfo::source)
                .containsExactly("7", "r-1", ModelInfo.Source.LIVE);
    }

    @Test
    void anEmptyOrFailedAnswerIsAnUpstreamError() {
        server.expect(requestTo("http://mlflow/api/2.0/mlflow/registered-models/alias?name=m&alias=champion"))
                .andRespond(withSuccess("{}", MediaType.APPLICATION_JSON));
        server.expect(requestTo("http://mlflow/api/2.0/mlflow/registered-models/alias?name=m&alias=champion"))
                .andRespond(withServerError());
        RestMlflowClient client = new RestMlflowClient(builder, "http://mlflow");
        assertThatThrownBy(() -> client.getAlias("m", "champion")).isInstanceOf(UpstreamException.class)
                .hasMessageContaining("no model version");
        assertThatThrownBy(() -> client.getAlias("m", "champion")).isInstanceOf(UpstreamException.class);
    }
}
