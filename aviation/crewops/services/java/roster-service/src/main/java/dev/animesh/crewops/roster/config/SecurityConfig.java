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
 * Internal API: callers present either the shared service token or a JWT with role scheduler.
 * Reads are also open to controller and viewer tokens.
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
                .addFilterBefore(new ServiceTokenFilter(props.serviceToken(), List.of("scheduler")),
                        BearerTokenAuthenticationFilter.class)
                .oauth2ResourceServer(o -> o.jwt(j -> j.jwtAuthenticationConverter(new RealmRolesConverter())));
        return http.build();
    }
}
