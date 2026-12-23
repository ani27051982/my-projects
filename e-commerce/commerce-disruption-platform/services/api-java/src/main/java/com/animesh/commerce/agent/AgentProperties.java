// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * How to reach the agent service, with separate limits for each kind of call so that a slow one
 * cannot use up the others.
 *
 * @param clientRegistration name of the Keycloak client this service signs in with
 */
@ConfigurationProperties("commerce.agent")
public record AgentProperties(String baseUrl, String clientRegistration, Limits triage, Limits knowledge) {
    /**
     * @param timeout  limit for one call
     * @param window   calls the breaker looks at; it opens when half of them failed
     * @param pauseFor how long the breaker stays open
     * @param atOnce   calls that may run at the same time
     */
    public record Limits(Duration timeout, int window, Duration pauseFor, int atOnce) { }
}
