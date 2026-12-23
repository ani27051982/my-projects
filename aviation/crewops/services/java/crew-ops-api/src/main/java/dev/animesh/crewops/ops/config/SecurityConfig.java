// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import jakarta.servlet.DispatcherType;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;

import dev.animesh.crewops.common.security.RealmRolesConverter;

/**
 * OAuth2 resource server. Roles come from realm_access.roles: viewer can only read; approving a
 * scenario needs controller; approving a change request needs rules-owner or ml-owner (the kind
 * check and the four-eyes check are in ChangeRequestService).
 */
@Configuration(proxyBeanMethods = false)
public class SecurityConfig {

    static final String[] ALL_ROLES = {"controller", "scheduler", "viewer", "rules-owner", "ml-owner"};

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
        http.csrf(c -> c.disable())
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(a -> a
                        .dispatcherTypeMatchers(DispatcherType.ASYNC, DispatcherType.ERROR).permitAll()
                        .requestMatchers("/actuator/health/**", "/actuator/info", "/actuator/prometheus", "/actuator/circuitbreakers",
                                "/v3/api-docs/**", "/swagger-ui/**", "/swagger-ui.html").permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/v1/**").hasAnyRole(ALL_ROLES)
                        .requestMatchers(HttpMethod.POST, "/api/v1/scenarios/*/approve", "/api/v1/scenarios/*/reject",
                                "/api/v1/scenarios/*/resolve")
                        .hasRole("controller")
                        .requestMatchers(HttpMethod.POST, "/api/v1/scenarios").hasAnyRole("controller", "scheduler")
                        .requestMatchers(HttpMethod.POST, "/api/v1/change-requests/*/approve")
                        .hasAnyRole("rules-owner", "ml-owner")
                        .requestMatchers(HttpMethod.POST, "/api/v1/change-requests")
                        .hasAnyRole("rules-owner", "ml-owner", "controller", "scheduler")
                        .anyRequest().denyAll())
                .oauth2ResourceServer(o -> o.jwt(j -> j.jwtAuthenticationConverter(new RealmRolesConverter())));
        return http.build();
    }
}
