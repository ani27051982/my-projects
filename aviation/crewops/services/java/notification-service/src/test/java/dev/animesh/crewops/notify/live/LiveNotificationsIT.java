// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.live;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.net.URI;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.interfaces.RSAPrivateKey;
import java.security.interfaces.RSAPublicKey;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import org.apache.kafka.clients.admin.NewTopic;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.MessageListenerContainer;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.kafka.core.ProducerFactory;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketHttpHeaders;
import org.springframework.web.socket.WebSocketSession;
import org.springframework.web.socket.client.standard.StandardWebSocketClient;
import org.springframework.web.socket.handler.TextWebSocketHandler;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.mongodb.MongoDBContainer;

import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.notify.support.IntegrationTestBase;

/** The console's live feed over a real WebSocket, with real signed JWTs. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"crewops.notify.live.heartbeat=400ms"})
@ActiveProfiles("test")
class LiveNotificationsIT {

    @ServiceConnection
    static final MongoDBContainer MONGO = IntegrationTestBase.MONGO;

    @ServiceConnection
    static final KafkaContainer KAFKA = IntegrationTestBase.KAFKA;

    static final KeyPair REALM = rsa();

    @TestConfiguration(proxyBeanMethods = false)
    static class Decoder {
        @Bean
        @Primary
        JwtDecoder testJwtDecoder() {
            return NimbusJwtDecoder.withPublicKey((RSAPublicKey) REALM.getPublic()).build();
        }

        @Bean
        KafkaAdmin.NewTopics liveTopics() {
            return new KafkaAdmin.NewTopics(topic(Topics.ROSTER_CHANGED), topic(Topics.BRIEFING_READY),
                    topic(Topics.RISK_ITEMS), topic(Topics.RECOVERY_OPTIONS));
        }

        @Bean
        KafkaTemplate<String, String> liveKafkaTemplate(ProducerFactory<String, String> producers) {
            return new KafkaTemplate<>(producers);
        }

        private static NewTopic topic(String name) {
            return TopicBuilder.name(name).partitions(1).replicas(1).build();
        }
    }

    @LocalServerPort
    int port;

    @Autowired
    KafkaTemplate<String, String> kafka;

    @Autowired
    KafkaListenerEndpointRegistry listeners;

    @Autowired
    LiveHub hub;

    /** Collects every text message and the close status of one socket. */
    static final class Recorder extends TextWebSocketHandler {
        final BlockingQueue<JsonNode> messages = new LinkedBlockingQueue<>();
        final CompletableFuture<CloseStatus> closed = new CompletableFuture<>();

        @Override
        protected void handleTextMessage(WebSocketSession session, TextMessage message) {
            messages.add(EventJson.mapper().readTree(message.getPayload()));
        }

        @Override
        public void afterConnectionClosed(WebSocketSession session, CloseStatus status) {
            closed.complete(status);
        }

        JsonNode next(String type) throws InterruptedException {
            long deadline = System.currentTimeMillis() + 20_000;
            while (System.currentTimeMillis() < deadline) {
                JsonNode m = messages.poll(500, TimeUnit.MILLISECONDS);
                if (m != null && type.equals(m.path("type").asString())) {
                    return m;
                }
            }
            throw new AssertionError("no " + type + " message");
        }
    }

    @BeforeEach
    void listenerAssigned() {
        MessageListenerContainer container = listeners.getListenerContainer(LiveFeedListener.ID);
        long deadline = System.currentTimeMillis() + 30_000;
        while (System.currentTimeMillis() < deadline
                && (container.getAssignedPartitions() == null || container.getAssignedPartitions().size() < 4)) {
            Thread.onSpinWait();
        }
        assertThat(container.getAssignedPartitions()).hasSize(4);
    }

    private WebSocketSession open(Recorder recorder, String query, WebSocketHttpHeaders headers) throws Exception {
        return new StandardWebSocketClient()
                .execute(recorder, headers, URI.create("ws://localhost:" + port + "/ws/notifications" + query))
                .get(10, TimeUnit.SECONDS);
    }

    @Test
    void aConsoleWithAnOpsTokenGetsRosterChangesRiskItemsAndHeartbeats() throws Exception {
        Recorder recorder = new Recorder();
        WebSocketSession session = open(recorder, "?access_token=" + token("ops-anna", List.of("controller"), 300),
                new WebSocketHttpHeaders());
        assertThat(session.isOpen()).isTrue();
        assertThat(recorder.next("heartbeat").path("data").path("at").asString()).isNotBlank();

        kafka.send(Topics.ROSTER_CHANGED, "opt-live", """
                {"event_id": "e-live-1", "occurred_at": "2026-03-02T10:00:00Z", "option_id": "opt-live",
                 "roster_version": 120, "crew_ids": ["C-041"], "changes": []}""").get();
        JsonNode roster = recorder.next("roster.changed");
        assertThat(roster.path("data").path("option_id").asString()).isEqualTo("opt-live");
        assertThat(roster.path("data").path("roster_version").asInt()).isEqualTo(120);

        kafka.send(Topics.RISK_ITEMS, "run-1", """
                {"event_id": "e-risk-1", "run_id": "run-1", "items": []}""").get();
        assertThat(recorder.next("risk.items").path("data").path("run_id").asString()).isEqualTo("run-1");

        // Not JSON: skipped, the socket stays open.
        kafka.send(Topics.BRIEFING_READY, "b", "not json").get();
        assertThat(recorder.next("heartbeat")).isNotNull();
        assertThat(session.isOpen()).isTrue();
        session.close();
    }

    @Test
    void theTokenMayAlsoComeInTheAuthorizationHeader() throws Exception {
        WebSocketHttpHeaders headers = new WebSocketHttpHeaders();
        headers.setBearerAuth(token("vic", List.of("viewer"), 300));
        Recorder recorder = new Recorder();
        WebSocketSession session = open(recorder, "", headers);
        assertThat(recorder.next("heartbeat")).isNotNull();
        session.close();
    }

    @Test
    void noTokenAWrongRoleOrAForeignTokenIsRefusedAtTheHandshake() throws Exception {
        assertThatThrownBy(() -> open(new Recorder(), "", new WebSocketHttpHeaders())).hasMessageContaining("401");
        assertThatThrownBy(() -> open(new Recorder(), "?access_token=" + token("crew-c041", List.of("crew"), 300),
                new WebSocketHttpHeaders())).hasMessageContaining("403");
        assertThatThrownBy(() -> open(new Recorder(), "?access_token=not-a-jwt", new WebSocketHttpHeaders()))
                .hasMessageContaining("401");
    }

    @Test
    void aSocketIsClosedOnceItsTokenExpires() throws Exception {
        Recorder recorder = new Recorder();
        open(recorder, "?access_token=" + token("ops-anna", List.of("controller"), 2), new WebSocketHttpHeaders());
        CloseStatus status = recorder.closed.get(15, TimeUnit.SECONDS);
        assertThat(status.getCode()).isEqualTo(LiveHub.TOKEN_EXPIRED);
        long deadline = System.currentTimeMillis() + 5000;
        while (hub.sessions() > 0 && System.currentTimeMillis() < deadline) {
            Thread.sleep(100);
        }
        assertThat(hub.sessions()).isZero();
    }

    private static String token(String user, List<String> roles, int seconds) throws Exception {
        Instant now = Instant.now();
        JWTClaimsSet claims = new JWTClaimsSet.Builder().subject(user).claim("preferred_username", user)
                .issuer("http://keycloak.test/realms/crewops")
                .issueTime(Date.from(now)).expirationTime(Date.from(now.plusSeconds(seconds)))
                .claim("realm_access", Map.of("roles", roles)).build();
        SignedJWT jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID("k").build(), claims);
        jwt.sign(new RSASSASigner((RSAPrivateKey) REALM.getPrivate()));
        return jwt.serialize();
    }

    private static KeyPair rsa() {
        try {
            KeyPairGenerator g = KeyPairGenerator.getInstance("RSA");
            g.initialize(2048);
            return g.generateKeyPair();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
