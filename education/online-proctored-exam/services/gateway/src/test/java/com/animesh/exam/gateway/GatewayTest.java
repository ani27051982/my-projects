// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import java.net.URI;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse.BodyHandlers;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.context.ActiveProfiles;

/** Both profiles are on, as after a mistake in a deployment: the production rules must win. */
@ActiveProfiles({"prod", "local"})
class GatewayTest extends GatewayRunning {
    private static final String SAVE = "/api/v1/attempts/a1/answers";
    private static final String MEASURE = "/api/v1/attempts/a1/proctor/windows";
    @Autowired LogExport logExport;

    private static String token(String audience, String user, Instant expires, RSAKey signer) throws JOSEException {
        SignedJWT jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID("k1").build(),
                new JWTClaimsSet.Builder().issuer("http://issuer/realms/exam").audience(audience).subject(user)
                        .claim("tenant_id", "north").expirationTime(Date.from(expires)).build());
        jwt.sign(new RSASSASigner(signer));
        return "Bearer " + jwt.serialize();
    }

    /** Somebody nobody has counted yet. */
    private static String someone() throws JOSEException {
        return token("exam-api", "u-" + UUID.randomUUID(), Instant.now().plusSeconds(300), KEY);
    }

    @Test
    void passesCallsOnWithATraceAndWithoutADemoUser() throws Exception {
        var answer = call("GET", "/api/v1/exams?page=2", null, "Authorization", someone(), "X-User-ID", "admin");
        assertThat(answer.statusCode()).isEqualTo(200);
        String trace = answer.headers().firstValue("X-Trace-Id").orElseThrow();
        assertThat(trace).hasSize(32);
        assertThat(SEEN).hasSize(1).first().asString().startsWith("GET /v1/exams?page=2 user=null").contains(trace);
        assertThat(answer.headers().firstValue("Server")).isEmpty();
        assertThat(answer.headers().firstValue("Cache-Control")).contains("no-store");
    }

    @Test
    void theAppIsPublicAndTheApiNeedsAValidToken() throws Exception {
        assertThat(call("GET", "/", null).body()).isEqualTo("the web app");
        assertThat(call("POST", "/", "x").statusCode()).as("nothing is sent to the web server").isEqualTo(404);
        var nobody = call("GET", "/api/v1/exams", null);
        assertThat(nobody.statusCode()).isEqualTo(401);
        assertThat(nobody.body()).isEqualTo("{\"error\":{\"code\":\"UNAUTHORIZED\",\"message\":\"sign in first\"}}");
        assertThat(nobody.headers().firstValue("X-Trace-Id")).isPresent();

        Instant later = Instant.now().plusSeconds(300);
        for (String bad : List.of(token("another-service", "u", later, KEY), token("exam-api", "u", later, key()),
                token("exam-api", "u", Instant.now().minusSeconds(300), KEY), "Bearer nonsense")) {
            assertThat(call("GET", "/api/v1/exams", null, "Authorization", bad).statusCode()).isEqualTo(401);
        }
        assertThat(SEEN).isEmpty();
    }

    @Test
    void whoSendsTooMuchOfOneKindCanStillSaveAnswers() throws Exception {
        String person = someone();
        List<Integer> measured = new ArrayList<>();
        for (int sent = 0; sent < 12; sent++) measured.add(call("POST", MEASURE, "{}", "Authorization", person).statusCode());
        assertThat(measured).startsWith(Collections.nCopies(10, 200).toArray(Integer[]::new)).contains(429);
        var refused = call("POST", MEASURE, "{}", "Authorization", person);
        assertThat(refused.body()).contains("TOO_MANY_REQUESTS");
        assertThat(refused.headers().firstValueAsLong("Retry-After").orElseThrow()).isEqualTo(1);

        assertThat(call("PUT", SAVE, "{}", "Authorization", person).statusCode()).isEqualTo(200);
        assertThat(call("POST", MEASURE, "{}", "Authorization", someone()).statusCode()).as("a neighbour at the same address").isEqualTo(200);
        String metrics = http.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + managementPort + "/actuator/prometheus")).build(),
                BodyHandlers.ofString()).body();
        assertThat(metrics).containsPattern("exam_gateway_refused_total\\{lane=\"measurements\".*} [1-9]");
    }

    @Test
    void bigBodiesAreRefused() throws Exception {
        assertThat(call("PUT", SAVE, "x".repeat(300_000), "Authorization", someone()).statusCode()).isEqualTo(413);
        assertThat(SEEN).isEmpty();
    }

    @Test
    void aSilentServiceGivesOneClearAnswerAndIsNotAskedAgain() throws Exception {
        delay = 1500;
        var answer = call("PUT", SAVE, "{}", "Authorization", someone());
        assertThat(answer.statusCode()).isEqualTo(503);
        assertThat(answer.body()).contains("\"UNAVAILABLE\"");
        assertThat(answer.headers().firstValue("Retry-After")).contains("5");
        assertThat(SEEN).as("the browser sends it again, not the gateway").hasSize(1);
    }

    @Test
    void healthAndLogsHaveTheirOwnDoors() throws Exception {
        assertThat(call("GET", "/actuator/health", null).body()).as("not on the public port").isEqualTo("the web app");
        var health = http.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + managementPort
                + "/actuator/health/liveness")).build(), BodyHandlers.ofString());
        assertThat(health.body()).contains("UP");
        assertThat(logExport.isRunning()).isTrue();
        LoggerFactory.getLogger("test").warn("a line for the collector");
        for (int i = 0; i < 80 && LOGS.stream().noneMatch(line -> line.contains("a line for the collector")); i++) Thread.sleep(100);
        assertThat(LOGS).anyMatch(line -> line.contains("a line for the collector"));
        logExport.stop();
        assertThat(logExport.isRunning()).isFalse();
        logExport.start();
    }
}
