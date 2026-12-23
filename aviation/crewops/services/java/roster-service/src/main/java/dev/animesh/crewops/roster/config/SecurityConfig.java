// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.config;

import java.util.List;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.oauth2.server.resource.web.authentication.BearerTokenAuthenticationFilter;
import org.springframework.security.web.SecurityFilterChain;

import dev.animesh.crewops.common.security.RealmRolesConverter;
import dev.animesh.crewops.common.security.ServiceTokenFilter;

/**
 * Internal API: callers present a Keycloak JWT with realm role scheduler. crew-ops-api gets one with
 * the client-credentials grant for its service account (workload identity: no shared secret, and in
 * Kubernetes the client authenticates with its projected service account token). Reads are also open
 * to controller and viewer tokens. The old shared X-Service-Token is accepted only when
 * crewops.roster.service-token-enabled is on (SERVICE_TOKEN_ENABLED, local Compose).
 */
@Configuration(proxyBeanMethods = false)
public class SecurityConfig {

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http, RosterProperties props) throws Exception {
        http.csrf(c -> c.disable())
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(a -> a
                        .requestMatchers("/actuator/health/**", "/actuator/info", "/actuator/prometheus",
                                "/v3/api-docs/**", "/swagger-ui/**", "/swagger-ui.html").permitAll()
                        .requestMatchers(HttpMethod.GET, "/rosters/**", "/crews/**")
                        .hasAnyRole("scheduler", "controller", "viewer")
                        .anyRequest().hasRole("scheduler"))
                .addFilterBefore(serviceTokenFilter(props),
                        BearerTokenAuthenticationFilter.class)
                .oauth2ResourceServer(o -> o.jwt(j -> j.jwtAuthenticationConverter(new RealmRolesConverter())));
        return http.build();
    }

    /** With the flag off the filter has no token, so X-Service-Token is ignored and only JWTs count. */
    static ServiceTokenFilter serviceTokenFilter(RosterProperties props) {
        return new ServiceTokenFilter(props.serviceTokenEnabled() ? props.serviceToken() : null, List.of("scheduler"));
    }
}
