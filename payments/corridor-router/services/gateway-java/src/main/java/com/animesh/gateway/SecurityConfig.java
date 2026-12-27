// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import java.util.List;
import java.util.Map;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.config.annotation.web.reactive.EnableWebFluxSecurity;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.web.server.SecurityWebFilterChain;
import reactor.core.publisher.Mono;

/**
 * Checks the signature, issuer, lifetime and audience of every bearer token. Operator paths need the
 * realm role "operator"; the payout API checks the same again.
 */
@Configuration
@EnableWebFluxSecurity
public class SecurityConfig {
    @Bean
    SecurityWebFilterChain security(ServerHttpSecurity http) {
        return http.csrf(ServerHttpSecurity.CsrfSpec::disable)
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                .authorizeExchange(paths -> paths
                        .pathMatchers("/api/v1/admin/**").hasRole("OPERATOR")
                        .pathMatchers("/api/**", "/actuator/**", "/readyz").permitAll()
                        .anyExchange().denyAll())
                .oauth2ResourceServer(oauth -> oauth
                        .authenticationEntryPoint((exchange, error) -> Problems.write(exchange.getResponse(),
                                HttpStatus.UNAUTHORIZED, "The access token is missing or not valid"))
                        .jwt(jwt -> jwt.jwtAuthenticationConverter(SecurityConfig::withRoles)))
                .exceptionHandling(errors -> errors
                        .authenticationEntryPoint((exchange, error) -> Problems.write(exchange.getResponse(),
                                HttpStatus.UNAUTHORIZED, "Sign in first"))
                        .accessDeniedHandler((exchange, error) -> Problems.write(exchange.getResponse(),
                                HttpStatus.FORBIDDEN, "This role may not do that")))
                .build();
    }

    static Mono<AbstractAuthenticationToken> withRoles(Jwt jwt) {
        Object access = jwt.getClaims().get("realm_access");
        List<?> roles = access instanceof Map<?, ?> map && map.get("roles") instanceof List<?> list ? list : List.of();
        return Mono.just(new JwtAuthenticationToken(jwt, roles.stream()
                .map(role -> new SimpleGrantedAuthority("ROLE_" + String.valueOf(role).toUpperCase())).toList()));
    }
}
