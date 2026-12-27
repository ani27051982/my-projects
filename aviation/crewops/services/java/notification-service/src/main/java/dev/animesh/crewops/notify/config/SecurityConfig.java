// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import java.util.List;

import jakarta.servlet.http.HttpServletRequest;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.oauth2.server.resource.web.BearerTokenResolver;
import org.springframework.security.oauth2.server.resource.web.DefaultBearerTokenResolver;
import org.springframework.security.oauth2.server.resource.web.authentication.BearerTokenAuthenticationFilter;
import org.springframework.security.web.SecurityFilterChain;

import dev.animesh.crewops.common.security.RealmRolesConverter;
import dev.animesh.crewops.common.security.ServiceTokenFilter;
import dev.animesh.crewops.notify.live.LiveSocketHandler;

/**
 * Callers present a valid JWT from the realm (the crew app acknowledges with the crew member's token) or,
 * for local Compose, the shared service token. Whose messages a caller may see is checked in
 * MessageController. The console's live feed /ws/notifications needs an ops
 * role and is the one path where the token may come as ?access_token=, because browsers cannot set
 * headers on a WebSocket; everywhere else a token in the query is ignored.
 */
@Configuration(proxyBeanMethods = false)
public class SecurityConfig {

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http, NotifyProperties props) throws Exception {
        http.csrf(c -> c.disable())
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(a -> a
                        .requestMatchers("/actuator/health/**", "/actuator/info", "/actuator/prometheus", "/actuator/circuitbreakers",
                                "/v3/api-docs/**", "/swagger-ui/**", "/swagger-ui.html").permitAll()
                        .requestMatchers(LiveSocketHandler.PATH).hasAnyRole(props.live().roles().toArray(String[]::new))
                        .anyRequest().authenticated())
                .addFilterBefore(new ServiceTokenFilter(props.serviceTokenEnabled() ? props.serviceToken() : null, List.of("scheduler")),
                        BearerTokenAuthenticationFilter.class)
                .oauth2ResourceServer(o -> o
                        .bearerTokenResolver(new LiveFeedTokenResolver())
                        .jwt(j -> j.jwtAuthenticationConverter(new RealmRolesConverter())));
        return http.build();
    }

    /** Authorization header everywhere; also ?access_token= on the live feed path only. */
    static final class LiveFeedTokenResolver implements BearerTokenResolver {

        private final DefaultBearerTokenResolver headerOnly = new DefaultBearerTokenResolver();
        private final DefaultBearerTokenResolver withQuery = new DefaultBearerTokenResolver();

        LiveFeedTokenResolver() {
            withQuery.setAllowUriQueryParameter(true);
        }

        @Override
        public String resolve(HttpServletRequest request) {
            String path = request.getRequestURI().substring(request.getContextPath().length());
            return LiveSocketHandler.PATH.equals(path) ? withQuery.resolve(request) : headerOnly.resolve(request);
        }
    }
}
