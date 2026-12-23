// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.ops.client.RosterStandIn.Reply;
import dev.animesh.crewops.ops.config.OpsProperties.RosterAuth;
import dev.animesh.crewops.ops.config.OpsProperties.RosterAuthMode;
import dev.animesh.crewops.ops.domain.UpstreamException;

/** crew-ops-api's identity towards roster-service: Keycloak client-credentials tokens, or the Compose-only shared token. */
class RosterCredentialsTest {

    private static final String TOKEN = """
            {"access_token": "tok-%d", "token_type": "Bearer", "expires_in": 300}""";

    private final RosterStandIn stand = newStandIn();

    @AfterEach
    void close() {
        stand.close();
    }

    private static RosterStandIn newStandIn() {
        try {
            return new RosterStandIn();
        } catch (java.io.IOException e) {
            throw new IllegalStateException(e);
        }
    }

    private RosterGateway gateway(org.springframework.http.client.ClientHttpRequestInterceptor auth) {
        return new HttpRosterGateway(RestClient.builder().requestInterceptor(auth), stand.url(), null);
    }

    private RosterAuth auth(String secret, String assertionFile) {
        return new RosterAuth(RosterAuthMode.CLIENT_CREDENTIALS, stand.url() + "/realms/crewops/token", "crew-ops-api",
                secret, assertionFile, "roster", Duration.ofSeconds(2));
    }

    @Test
    void aClientCredentialsTokenIsFetchedOnceAndSentAsBearer() {
        stand.on("/realms/crewops/token", n -> Reply.ok(TOKEN.formatted(n)));
        stand.on("/rosters/version", n -> Reply.ok("{\"version\": 7}"));
        RosterGateway roster = gateway(RosterCredentials.clientCredentials(auth("s3cret", null)));

        assertThat(roster.currentVersion()).isEqualTo(7);
        assertThat(roster.currentVersion()).isEqualTo(7);

        assertThat(stand.hits("/realms/crewops/token")).as("token cached until it expires").isEqualTo(1);
        RosterStandIn.Seen tokenCall = stand.seen.stream().filter(s -> s.path().endsWith("/token")).findFirst().orElseThrow();
        assertThat(tokenCall.body()).contains("grant_type=client_credentials").contains("scope=roster");
        assertThat(tokenCall.header("Authorization")).startsWith("Basic ");
        assertThat(stand.seen.stream().filter(s -> s.path().equals("/rosters/version")))
                .allSatisfy(s -> {
                    assertThat(s.header("Authorization")).isEqualTo("Bearer tok-1");
                    assertThat(s.header("X-Service-Token")).isNull();
                });
    }

    @Test
    void aKubernetesServiceAccountTokenIsSentAsTheClientAssertionAndReReadEachTime(@TempDir Path dir) throws Exception {
        Path projected = dir.resolve("token");
        Files.writeString(projected, "k8s-sa-jwt-1\n");
        stand.on("/realms/crewops/token", n -> Reply.ok("""
                {"access_token": "tok-%d", "token_type": "Bearer", "expires_in": 1}""".formatted(n)));
        stand.on("/rosters/version", n -> Reply.ok("{\"version\": 9}"));
        RosterGateway roster = gateway(RosterCredentials.clientCredentials(auth(null, projected.toString())));

        assertThat(roster.currentVersion()).isEqualTo(9);
        RosterStandIn.Seen first = stand.seen.stream().filter(s -> s.path().endsWith("/token")).findFirst().orElseThrow();
        assertThat(first.body())
                .contains("client_assertion_type=" + java.net.URLEncoder.encode(RosterCredentials.JWT_BEARER,
                        java.nio.charset.StandardCharsets.UTF_8))
                .contains("client_assertion=k8s-sa-jwt-1")
                .contains("client_id=crew-ops-api");
        assertThat(first.header("Authorization")).as("no secret is sent").isNull();

        // The kubelet rotates the projected token; the next token request reads the new one.
        Files.writeString(projected, "k8s-sa-jwt-2");
        assertThat(roster.currentVersion()).isEqualTo(9);
        RosterStandIn.Seen second = stand.seen.stream().filter(s -> s.path().endsWith("/token")).reduce((a, b) -> b)
                .orElseThrow();
        assertThat(second.body()).contains("client_assertion=k8s-sa-jwt-2");
    }

    @Test
    void aFailedTokenRequestIsAnUpstreamFailureThatTheBreakerCounts() {
        stand.on("/realms/crewops/token", n -> new Reply(401, "{\"error\": \"invalid_client\"}", 0));
        RosterGateway roster = gateway(RosterCredentials.clientCredentials(auth("wrong", null)));
        assertThatThrownBy(roster::currentVersion).isInstanceOf(UpstreamException.class);
        assertThat(stand.hits("/rosters/version")).isZero();
        assertThatThrownBy(() -> RosterCredentials.read(Path.of("/nonexistent/token")))
                .hasMessageContaining("client assertion");
    }

    @Test
    void theSharedServiceTokenIsOnlyForCompose() {
        stand.on("/rosters/version", n -> Reply.ok("{\"version\": 3}"));
        assertThat(gateway(RosterCredentials.serviceToken("compose-token")).currentVersion()).isEqualTo(3);
        assertThat(stand.seen.getFirst().header("X-Service-Token")).isEqualTo("compose-token");
        assertThat(stand.seen.getFirst().header("Authorization")).isNull();

        assertThatThrownBy(() -> RosterCredentials.serviceToken(" ")).hasMessageContaining("SERVICE_TOKEN");
        assertThatThrownBy(() -> RosterCredentials.clientCredentials(new RosterAuth(RosterAuthMode.CLIENT_CREDENTIALS,
                "", "crew-ops-api", null, null, null, Duration.ofSeconds(1)))).hasMessageContaining("OIDC_TOKEN_URI");
    }

    @Test
    void applySendsTheOptionIdAsIdempotencyKey() {
        stand.on("/rosters/apply", n -> Reply.ok("{\"applied\": true, \"roster_version\": 12}"));
        RosterGateway roster = gateway(RosterCredentials.serviceToken("t"));
        roster.apply(new RosterGateway.ApplyCommand("opt-9", "sc-9", 11, "ops-anna", java.util.List.of()));
        assertThat(stand.seen.getFirst().header("Idempotency-Key")).isEqualTo("opt-9");
    }
}
