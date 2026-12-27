// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import com.animesh.exam.api.ApiExceptionHandler.ErrorBody;
import com.animesh.exam.support.Caller;
import jakarta.servlet.DispatcherType;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.Instant;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.access.intercept.AuthorizationFilter;
import org.springframework.web.filter.OncePerRequestFilter;
import tools.jackson.databind.ObjectMapper;

/** Every call needs a signed token. Tenant, user and role come from its claims, never from the client. */
@Configuration
@Profile("prod")
public class ProductionSecurityConfiguration {
    @Bean
    SecurityFilterChain productionSecurity(HttpSecurity http, ObjectMapper mapper) throws Exception {
        return http.csrf(AbstractHttpConfigurer::disable)
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(requests -> requests
                        .dispatcherTypeMatchers(DispatcherType.ERROR).permitAll()
                        // Kubernetes probes and Prometheus carry no token. The web proxy forwards /v1 only,
                        // so these paths can't be reached from outside the cluster.
                        .requestMatchers("/actuator/health/**", "/actuator/prometheus").permitAll()
                        .requestMatchers(HttpMethod.GET, "/v1/exams", "/v1/exams/*", "/v1/proctoring/notice")
                                .hasAnyRole("STUDENT", "INSTRUCTOR", "REVIEWER", "ADMIN")
                        .requestMatchers("/v1/reviews/**", "/v1/policies/**").hasAnyRole("REVIEWER", "ADMIN")
                        .requestMatchers(HttpMethod.PUT, "/v1/attempts/*/marks").hasAnyRole("INSTRUCTOR", "ADMIN")
                        .requestMatchers(HttpMethod.POST, "/v1/exams/*/attempts").hasRole("STUDENT")
                        .requestMatchers("/v1/exams/*/attempts/current", "/v1/attempts", "/v1/attempts/**").hasRole("STUDENT")
                        .requestMatchers("/v1/exams/**", "/v1/question-banks", "/v1/question-banks/**").hasAnyRole("INSTRUCTOR", "ADMIN")
                        .anyRequest().denyAll())
                .oauth2ResourceServer(server -> server
                        .jwt(jwt -> jwt.jwtAuthenticationConverter(roleConverter())))
                .exceptionHandling(refusals -> refusals.accessDeniedHandler((request, response, error) -> {
                    response.setStatus(HttpServletResponse.SC_FORBIDDEN);
                    response.setContentType(MediaType.APPLICATION_JSON_VALUE);
                    mapper.writeValue(response.getWriter(), new ErrorBody(
                            new ErrorBody.Detail("FORBIDDEN", "your role may not do this"), Instant.now()));
                }))
                // After authorization, so that an anonymous request (a health probe) is already settled.
                .addFilterAfter(new TokenIdentityFilter(), AuthorizationFilter.class)
                .build();
    }

    private static JwtAuthenticationConverter roleConverter() {
        JwtAuthenticationConverter converter = new JwtAuthenticationConverter();
        converter.setJwtGrantedAuthoritiesConverter(token -> {
            String role = token.getClaimAsString("role");
            return role == null ? List.of() : List.of(new SimpleGrantedAuthority("ROLE_" + role.toUpperCase()));
        });
        return converter;
    }

    /** Replaces the identity headers with the token's claims, or removes them when there is no token. */
    static final class TokenIdentityFilter extends OncePerRequestFilter {
        @Override
        protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
                throws ServletException, IOException {
            chain.doFilter(new IdentityRequest(request, claims()), response);
        }

        private static Map<String, String> claims() {
            Map<String, String> identity = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
            identity.put(Caller.TENANT_HEADER, "");
            identity.put(Caller.USER_HEADER, "");
            identity.put(Caller.ROLE_HEADER, "");
            if (SecurityContextHolder.getContext().getAuthentication() instanceof JwtAuthenticationToken signedIn) {
                Jwt token = signedIn.getToken();
                identity.put(Caller.TENANT_HEADER, orEmpty(token.getClaimAsString("tenant_id")));
                identity.put(Caller.USER_HEADER, orEmpty(token.getSubject()));
                identity.put(Caller.ROLE_HEADER, orEmpty(token.getClaimAsString("role")));
            }
            return identity;
        }

        private static String orEmpty(String value) { return value == null ? "" : value; }
    }

    private static final class IdentityRequest extends HttpServletRequestWrapper {
        private final Map<String, String> identity;

        IdentityRequest(HttpServletRequest request, Map<String, String> identity) {
            super(request);
            this.identity = identity;
        }

        @Override
        public String getHeader(String name) {
            return identity.containsKey(name) ? identity.get(name) : super.getHeader(name);
        }

        @Override
        public Enumeration<String> getHeaders(String name) {
            return identity.containsKey(name) ? Collections.enumeration(List.of(identity.get(name))) : super.getHeaders(name);
        }
    }
}
