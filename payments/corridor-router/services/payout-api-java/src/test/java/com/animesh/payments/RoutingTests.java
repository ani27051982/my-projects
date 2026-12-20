// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.content;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import com.animesh.payments.routing.PolicyClient;
import com.animesh.payments.routing.PolicyClient.Context;
import com.animesh.payments.routing.PolicyClient.NoRouteException;
import com.animesh.payments.routing.PolicyClient.PolicyDecision;
import com.animesh.payments.routing.PolicyClient.RouteRequest;
import com.animesh.payments.routing.RouteCandidate;
import com.animesh.payments.routing.RouteSelector;
import com.animesh.payments.routing.RouteSelector.RouteSelection;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;

class RoutingTests {
    static final List<RouteCandidate> CANDIDATES = List.of(
            new RouteCandidate("atlas-swift", "atlas-bank", "SWIFT_GPI", 30, 12, 30),
            new RouteCandidate("summit-sepa", "summit-rails", "SEPA_INST", 12, 3, 2));

    static RouteRequest request(List<String> exclude) {
        return new RouteRequest("p#1", new Context("INR-EUR", 1000, 10, true, "FAMILY", "STANDARD"),
                CANDIDATES, exclude);
    }

    @Test
    void selectorUsesPolicyDecision() {
        PolicyClient policy = mock(PolicyClient.class);
        when(policy.choose(any())).thenReturn(new PolicyDecision("atlas-swift",
                Map.of("atlas-swift", 0.9, "summit-sepa", 0.1), "bandit-1", "bandit", true));
        RouteSelection s = new RouteSelector(policy).select(request(List.of())).orElseThrow();
        assertThat(s.routeId()).isEqualTo("atlas-swift");
        assertThat(s.policyVersion()).isEqualTo("bandit-1");
        assertThat(s.explored()).isTrue();
    }

    @Test
    void selectorFallsBackWhenPolicyFailsOrMisbehaves() {
        PolicyClient down = mock(PolicyClient.class);
        when(down.choose(any())).thenThrow(new ResourceAccessException("timeout"));
        RouteSelection s = new RouteSelector(down).select(request(List.of())).orElseThrow();
        assertThat(s.routeId()).isEqualTo("summit-sepa");
        assertThat(s.policyVersion()).isEqualTo(RouteSelector.FALLBACK_VERSION);
        assertThat(s.propensities()).containsEntry("summit-sepa", 1.0).containsEntry("atlas-swift", 0.0);

        PolicyClient rogue = mock(PolicyClient.class);
        when(rogue.choose(any())).thenReturn(new PolicyDecision("not-allowed", Map.of(), "v", "bandit", false));
        assertThat(new RouteSelector(rogue).select(request(List.of("summit-sepa"))).orElseThrow().routeId())
                .isEqualTo("atlas-swift");
        PolicyClient empty = mock(PolicyClient.class);
        when(empty.choose(any())).thenReturn(null);
        assertThat(new RouteSelector(empty).select(request(List.of())).orElseThrow().mode()).isEqualTo("fallback");
    }

    @Test
    void selectorReturnsEmptyWhenNothingIsLeft() {
        PolicyClient policy = mock(PolicyClient.class);
        when(policy.choose(any())).thenThrow(new NoRouteException("none"));
        assertThat(new RouteSelector(policy).select(request(List.of()))).isEmpty();
        assertThat(new RouteSelector(policy).select(request(List.of("atlas-swift", "summit-sepa")))).isEmpty();
    }

    @Test
    void policyClientSpeaksTheSnakeCaseApi() {
        RestClient.Builder builder = RestClient.builder().baseUrl("http://policy");
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        PolicyClient client = new PolicyClient(builder.build(), TestFixtures.properties());

        server.expect(requestTo("http://policy/v1/route"))
                .andExpect(content().json("{\"request_id\":\"p#1\",\"context\":{\"merchant_tier\":\"STANDARD\"},"
                        + "\"candidates\":[{\"route_id\":\"atlas-swift\",\"fee_bps\":30.0},{\"route_id\":\"summit-sepa\"}],\"exclude\":[]}"))
                .andRespond(withSuccess("{\"route_id\":\"summit-sepa\",\"propensities\":{\"summit-sepa\":1.0},"
                        + "\"policy_version\":\"v1\",\"mode\":\"bandit\",\"explored\":false,\"extra\":1}",
                        MediaType.APPLICATION_JSON));
        assertThat(client.choose(request(List.of())).routeId()).isEqualTo("summit-sepa");

        server.reset();
        server.expect(requestTo("http://policy/v1/route"))
                .andRespond(withStatus(HttpStatus.CONFLICT).body("{\"detail\":\"no route\"}"));
        assertThatThrownBy(() -> client.choose(request(List.of()))).isInstanceOf(NoRouteException.class);

        server.reset();
        server.expect(requestTo("http://policy/v1/route")).andRespond(withStatus(HttpStatus.UNPROCESSABLE_ENTITY));
        assertThatThrownBy(() -> client.choose(request(List.of())))
                .isNotInstanceOf(NoRouteException.class);

        server.reset();
        server.expect(requestTo("http://policy/v1/outcomes"))
                .andExpect(content().json("{\"route_id\":\"atlas-swift\",\"success\":false,\"latency_ms\":300,"
                        + "\"reason_text\":\"closed\"}"))
                .andRespond(withSuccess("{\"health\":{},\"reason\":{\"iso_code\":\"AC04\",\"confidence\":0.4,\"source\":\"embedding\",\"needs_review\":true}}",
                        MediaType.APPLICATION_JSON));
        assertThat(client.reportOutcome("atlas-swift", false, 300, "closed"))
                .isEqualTo(new PolicyClient.Reason("AC04", 0.4, "embedding", true));

        server.reset();
        server.expect(requestTo("http://policy/v1/outcomes"))
                .andRespond(withSuccess("{\"health\":{}}", MediaType.APPLICATION_JSON));
        assertThat(client.reportOutcome("atlas-swift", true, 30, null)).isNull();

        server.reset();
        server.expect(requestTo("http://policy/v1/outcomes")).andRespond(withServerError());
        assertThat(client.reportOutcome("atlas-swift", true, 30, null)).isNull();
        server.reset();
        server.expect(requestTo("http://policy/v1/admin/kill-switch?enabled=true"))
                .andExpect(header("X-Admin-Token", "adm"))
                .andRespond(withSuccess("{\"kill_switch\":true}", MediaType.APPLICATION_JSON));
        assertThat(client.setKillSwitch(true)).containsEntry("kill_switch", true);
        server.reset();
        server.expect(requestTo("http://policy/v1/admin/rollout"))
                .andRespond(withSuccess("{\"mode\":\"off\"}", MediaType.APPLICATION_JSON));
        assertThat(client.rollout()).containsEntry("mode", "off");
        server.reset();
        server.expect(requestTo("http://policy/v1/admin/rollout"))
                .andExpect(content().json("{\"mode\":\"canary\",\"canary_percent\":5}"))
                .andRespond(withSuccess("{\"mode\":\"canary\"}", MediaType.APPLICATION_JSON));
        assertThat(client.setRollout("canary", 5)).containsEntry("mode", "canary");
        assertThat(new PolicyClient(builder.build(), new com.animesh.payments.config.CorridorProperties(
                null, null, null, null, null))).isNotNull();
        server.verify();
    }
}
