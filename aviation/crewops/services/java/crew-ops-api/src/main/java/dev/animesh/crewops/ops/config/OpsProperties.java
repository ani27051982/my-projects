// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import java.time.Duration;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * crew-ops-api settings.
 *
 * @param rosterBaseUrl      roster-service base URL
 * @param rosterServiceToken shared secret sent as X-Service-Token to roster-service (rosterAuth.mode
 *                           SERVICE_TOKEN only, for local Compose)
 * @param mlflowBaseUrl      MLflow tracking server base URL
 * @param scenarioDeadline   how long the solver gets for a scenario
 * @param solveGrace         how long after that deadline an unanswered scenario waits before it is EXPIRED
 * @param applyGrace         how long an approval may be under way before the scenario is opened again
 * @param quietPeriod        a cluster that was rejected or has no legal plan is not opened again by a risk run
 *                           for this long, unless the roster or the crews at risk changed
 * @param riskStaleAfter     a risk board older than this is stale: one 15-minute cycle and the run's budget
 * @param idempotencyTtl     base TTL of idem:{key}; up to 10% jitter is added
 * @param sseTimeout         how long one server-sent-events connection stays open
 * @param rosterAuth         how crew-ops-api proves who it is to roster-service
 * @param loadShed           prioritised load shedding
 */
@ConfigurationProperties("crewops.ops")
public record OpsProperties(@DefaultValue("http://localhost:8082") String rosterBaseUrl,
                            String rosterServiceToken,
                            @DefaultValue("http://localhost:5000") String mlflowBaseUrl,
                            @DefaultValue("60s") Duration scenarioDeadline,
                            @DefaultValue("2m") Duration solveGrace,
                            @DefaultValue("2m") Duration applyGrace,
                            @DefaultValue("30m") Duration quietPeriod,
                            @DefaultValue("20m") Duration riskStaleAfter,
                            @DefaultValue("24h") Duration idempotencyTtl,
                            @DefaultValue("30m") Duration sseTimeout,
                            @DefaultValue RosterAuth rosterAuth,
                            @DefaultValue LoadShed loadShed) {

    public enum RosterAuthMode {
        /** Keycloak client-credentials token from the service account crew-ops-api (workload identity). */
        CLIENT_CREDENTIALS,
        /** The shared X-Service-Token; only for local Compose, roster-service must enable it too. */
        SERVICE_TOKEN
    }

    /**
     * @param mode                CLIENT_CREDENTIALS (default) or SERVICE_TOKEN
     * @param tokenUri            Keycloak token endpoint, e.g. http://keycloak:8080/realms/crewops/protocol/openid-connect/token
     * @param clientId            the confidential client whose service account calls roster-service
     * @param clientSecret        its secret; leave empty when a client assertion file is used
     * @param clientAssertionFile a Kubernetes projected service account token (audience: the realm)
     *                            sent as a JWT client assertion, which Keycloak 26.6 accepts in place
     *                            of a secret; re-read for every token request because the kubelet
     *                            rotates it
     * @param scope               optional scope to ask for
     * @param timeout             connect and read timeout of the token request
     */
    public record RosterAuth(@DefaultValue("CLIENT_CREDENTIALS") RosterAuthMode mode,
                             String tokenUri,
                             @DefaultValue("crew-ops-api") String clientId,
                             String clientSecret,
                             String clientAssertionFile,
                             String scope,
                             @DefaultValue("3s") Duration timeout) {
    }

    /**
     * @param enabled     shed load at all
     * @param lowLimit    reads (risk board refresh, lists, details) are shed once this many requests run
     * @param normalLimit other writes (open a scenario, raise a change request) are shed above this
     * @param retryAfter  Retry-After sent with a shed request
     */
    public record LoadShed(@DefaultValue("true") boolean enabled,
                           @DefaultValue("48") int lowLimit,
                           @DefaultValue("96") int normalLimit,
                           @DefaultValue("2s") Duration retryAfter) {
    }
}
