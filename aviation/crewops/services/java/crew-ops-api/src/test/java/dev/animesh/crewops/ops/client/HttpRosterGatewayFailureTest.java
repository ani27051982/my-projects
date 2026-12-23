// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withException;

import java.net.ConnectException;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyCommand;
import dev.animesh.crewops.ops.domain.UpstreamException;

/**
 * Applying a plan when roster-service cannot be reached, or when the call is never made (the token
 * request in the interceptor fails): both become an UpstreamException, so the breaker counts them.
 */
class HttpRosterGatewayFailureTest {

    private static final ApplyCommand COMMAND = new ApplyCommand("opt-1", "sc-1", 118, "ops-anna",
            List.of(Change.reserve("P-0412", "C-041", "R-007")));

    @Test
    void aConnectionFailureOnApplyIsAnUpstreamError() {
        RestClient.Builder builder = RestClient.builder();
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        server.expect(requestTo("http://roster/rosters/apply")).andRespond(withException(new ConnectException("refused")));

        assertThatThrownBy(() -> new HttpRosterGateway(builder, "http://roster", "tok").apply(COMMAND))
                .isInstanceOf(UpstreamException.class)
                .hasMessage("roster-service unavailable")
                .hasCauseInstanceOf(ResourceAccessException.class);
        server.verify();
    }

    @Test
    void aFailedTokenRequestOnApplyMeansTheCallWasNotMade() {
        RestClient.Builder builder = RestClient.builder().requestInterceptor((request, body, execution) -> {
            throw new IllegalStateException("keycloak token endpoint down");
        });

        assertThatThrownBy(() -> new HttpRosterGateway(builder, "http://roster", null).apply(COMMAND))
                .isInstanceOf(UpstreamException.class)
                .hasMessage("roster-service call not made: keycloak token endpoint down")
                .hasCauseInstanceOf(IllegalStateException.class);
    }
}
