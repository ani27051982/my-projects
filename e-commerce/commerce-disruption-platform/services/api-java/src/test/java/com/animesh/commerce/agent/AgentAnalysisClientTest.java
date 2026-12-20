// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

class AgentAnalysisClientTest {
    private static final String URL = "http://agent.test/internal/v1/disruptions/analyze";
    private RestClient.Builder builder;
    private MockRestServiceServer server;

    @BeforeEach
    void setUp() {
        builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
    }

    @Test
    void sendsServiceTokenAndReturnsAnalysis() {
        server.expect(requestTo(URL)).andExpect(method(HttpMethod.POST))
                .andExpect(header("X-Service-Token", "secret"))
                .andRespond(withSuccess("{\"status\":\"insufficient_evidence\"}", MediaType.APPLICATION_JSON));
        Map<String, Object> result = client("secret").analyze(Map.of("tenant_id", "tenant-a"));
        assertEquals("insufficient_evidence", result.get("status"));
        server.verify();
    }

    @Test
    void blankTokenNeverCallsTheService() {
        assertThrows(AgentUnavailableException.class, () -> client(" ").analyze(Map.of()));
        server.verify();
    }

    @Test
    void emptyBodyIsTreatedAsUnavailable() {
        server.expect(requestTo(URL)).andRespond(withStatus(HttpStatus.OK));
        assertThrows(AgentUnavailableException.class, () -> client("secret").analyze(Map.of()));
    }

    @Test
    void rejectedPayloadIsNotRetryable() {
        server.expect(requestTo(URL)).andRespond(withStatus(HttpStatus.UNPROCESSABLE_CONTENT));
        assertThrows(AgentRequestRejectedException.class, () -> client("secret").analyze(Map.of()));
    }

    @Test
    void badRequestIsNotRetryable() {
        server.expect(requestTo(URL)).andRespond(withStatus(HttpStatus.BAD_REQUEST));
        assertThrows(AgentRequestRejectedException.class, () -> client("secret").analyze(Map.of()));
    }

    @Test
    void wrongServiceTokenIsReportedAsUnavailable() {
        server.expect(requestTo(URL)).andRespond(withStatus(HttpStatus.UNAUTHORIZED));
        assertThrows(AgentUnavailableException.class, () -> client("secret").analyze(Map.of()));
    }

    @Test
    void serverErrorIsReportedAsUnavailable() {
        server.expect(requestTo(URL)).andRespond(withServerError());
        assertThrows(AgentUnavailableException.class, () -> client("secret").analyze(Map.of()));
    }

    @Test
    void ingestsKnowledgeThroughTheSameServiceCredential() {
        server.expect(requestTo("http://agent.test/internal/v1/knowledge/documents"))
                .andExpect(header("X-Service-Token", "secret"))
                .andRespond(withSuccess("{\"status\":\"indexed\",\"chunk_id\":\"c1\"}", MediaType.APPLICATION_JSON));
        assertEquals("c1", client("secret").ingest(Map.of("tenant_id", "tenant-a")).get("chunk_id"));
    }

    @Test
    void assessesEventsThroughTheSameServiceCredential() {
        server.expect(requestTo("http://agent.test/internal/v1/events/assess"))
                .andExpect(header("X-Service-Token", "secret"))
                .andRespond(withSuccess("{\"triage\":{},\"anomaly\":{}}", MediaType.APPLICATION_JSON));
        assertEquals(java.util.Set.of("triage", "anomaly"),
                client("secret").assessEvent(Map.of("tenant_id", "tenant-a")).keySet());
    }

    private AgentAnalysisClient client(String token) {
        return new AgentAnalysisClient(builder, "http://agent.test", token);
    }
}
