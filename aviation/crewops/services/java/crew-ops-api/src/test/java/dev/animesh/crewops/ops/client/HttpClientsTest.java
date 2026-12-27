// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.content;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withResourceNotFound;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyCommand;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyResponse;
import dev.animesh.crewops.ops.domain.RosterViolation;
import dev.animesh.crewops.ops.domain.UnprocessableException;
import dev.animesh.crewops.ops.domain.UpstreamException;

class HttpClientsTest {

    private final RestClient.Builder builder = RestClient.builder();
    private final MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
    private static final ApplyCommand COMMAND = new ApplyCommand("opt-1", "sc-1", 118, "ops-anna",
            List.of(Change.reserve("P-0412", "C-041", "R-007")));

    private HttpRosterGateway roster() {
        return new HttpRosterGateway(builder, "http://roster", "tok");
    }

    private void expectApply(org.springframework.test.web.client.ResponseCreator response) {
        server.expect(requestTo("http://roster/rosters/apply")).andExpect(method(HttpMethod.POST))
                .andExpect(header("X-Service-Token", "tok"))
                .andExpect(content().json("""
                        {"option_id": "opt-1", "scenario_id": "sc-1", "expected_version": 118, "approved_by": "ops-anna",
                         "changes": [{"type": "RESERVE", "pairing_id": "P-0412", "crew_id": "C-041", "other_crew_id": "R-007"}]}"""))
                .andRespond(response);
    }

    @Test
    void readsTheRosterVersion() {
        server.expect(requestTo("http://roster/rosters/version"))
                .andRespond(withSuccess("{\"version\": 118}", MediaType.APPLICATION_JSON));
        assertThat(roster().currentVersion()).isEqualTo(118);
        server.verify();
    }

    @Test
    void versionFailuresAreUpstreamErrors() {
        server.expect(requestTo("http://roster/rosters/version")).andRespond(withServerError());
        assertThatThrownBy(() -> roster().currentVersion()).isInstanceOf(UpstreamException.class);
        server.reset();
        server.expect(requestTo("http://roster/rosters/version")).andRespond(withSuccess());
        assertThatThrownBy(() -> roster().currentVersion()).isInstanceOf(UpstreamException.class);
    }

    @Test
    void mapsTheThreeApplyAnswers() {
        expectApply(withSuccess("{\"applied\": true, \"roster_version\": 119}", MediaType.APPLICATION_JSON));
        assertThat(roster().apply(COMMAND)).isEqualTo(new ApplyResponse.Applied(119));

        server.reset();
        expectApply(withStatus(HttpStatus.CONFLICT).contentType(MediaType.APPLICATION_JSON)
                .body("{\"applied\": false, \"current_version\": 120}"));
        assertThat(roster().apply(COMMAND)).isEqualTo(new ApplyResponse.VersionMoved(120));

        server.reset();
        expectApply(withStatus(HttpStatus.UNPROCESSABLE_CONTENT).contentType(MediaType.APPLICATION_JSON)
                .body("{\"applied\": false, \"violations\": [{\"crew_id\": \"R-007\", \"code\": \"MIN_REST\", \"detail\": \"d\"}]}"));
        assertThat(roster().apply(COMMAND)).isEqualTo(
                new ApplyResponse.GuardFailed(List.of(new RosterViolation("R-007", "MIN_REST", "d"))));
    }

    @Test
    void aBadRequestFromTheRosterIsAPlanThatNoLongerFits() {
        expectApply(withStatus(HttpStatus.BAD_REQUEST).contentType(MediaType.APPLICATION_PROBLEM_JSON)
                .body("{\"title\": \"Bad Request\", \"status\": 400, \"detail\": \"unknown crew C-041\"}"));
        assertThat(roster().apply(COMMAND)).isEqualTo(new ApplyResponse.InvalidPlan("unknown crew C-041"));
        server.reset();
        expectApply(withStatus(HttpStatus.BAD_REQUEST).contentType(MediaType.APPLICATION_JSON).body("{}"));
        assertThat(roster().apply(COMMAND)).isEqualTo(new ApplyResponse.InvalidPlan("roster-service cannot apply this plan"));
    }

    @Test
    void otherApplyAnswersAreUpstreamErrors() {
        expectApply(withServerError());
        assertThatThrownBy(() -> roster().apply(COMMAND)).isInstanceOf(UpstreamException.class).hasMessageContaining("500");
        server.reset();
        expectApply(withSuccess());
        assertThatThrownBy(() -> roster().apply(COMMAND)).isInstanceOf(UpstreamException.class);
    }

    @Test
    void noServiceTokenMeansNoHeader() {
        server.expect(requestTo("http://roster/rosters/version"))
                .andExpect(request -> assertThat(request.getHeaders().containsHeader("X-Service-Token")).isFalse())
                .andRespond(withSuccess("{\"version\": 1}", MediaType.APPLICATION_JSON));
        assertThat(new HttpRosterGateway(builder, "http://roster", " ").currentVersion()).isEqualTo(1);
    }

    @Test
    void mlflowAliasIsSetThroughTheRegistryApi() {
        server.expect(requestTo("http://mlflow/api/2.0/mlflow/registered-models/alias"))
                .andExpect(method(HttpMethod.POST))
                .andExpect(content().json("{\"name\": \"delay-forecaster\", \"alias\": \"champion\", \"version\": \"7\"}"))
                .andRespond(withSuccess());
        new RestMlflowClient(builder, "http://mlflow").setAlias("delay-forecaster", "champion", "7");
        server.verify();

        server.reset();
        server.expect(requestTo("http://mlflow/api/2.0/mlflow/registered-models/alias")).andRespond(withServerError());
        assertThatThrownBy(() -> new RestMlflowClient(builder, "http://mlflow").setAlias("m", "champion", "1"))
                .isInstanceOf(UpstreamException.class);

        server.reset();
        server.expect(requestTo("http://mlflow/api/2.0/mlflow/registered-models/alias")).andRespond(withResourceNotFound());
        assertThatThrownBy(() -> new RestMlflowClient(builder, "http://mlflow").setAlias("m", "champion", "1"))
                .isInstanceOf(UnprocessableException.class).hasMessageContaining("no version 1 of m");
    }
}
