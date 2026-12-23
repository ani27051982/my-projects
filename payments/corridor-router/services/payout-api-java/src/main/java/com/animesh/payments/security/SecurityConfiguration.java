// Author: Animesh Kumar Dubey
package com.animesh.payments.security;

import jakarta.servlet.DispatcherType;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.convert.converter.Converter;
import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.security.web.SecurityFilterChain;

/**
 * Two kinds of caller. Merchants send an API key or a client token, which {@link ApiKeyFilter} turns
 * into a merchant id on every /api request. Operators sign in with Keycloak and call /api/v1/admin with a bearer token that
 * must carry the realm role "operator".
 */
@Configuration
public class SecurityConfiguration {
    public static final String OPERATOR = "OPERATOR";
    static final String MERCHANT_ROLE = "ROLE_MERCHANT";

    @Bean
    SecurityFilterChain apiSecurity(HttpSecurity http) throws Exception {
        return http.csrf(csrf -> csrf.disable())
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        // An error page is not a sign-in problem: without this, a 500 reads as a 401.
                        .dispatcherTypeMatchers(DispatcherType.ERROR).permitAll()
                        .requestMatchers("/api/v1/admin/**").hasRole(OPERATOR)
                        .requestMatchers("/api/**").permitAll()
                        .requestMatchers("/actuator/health/**", "/actuator/health", "/actuator/info",
                                "/actuator/prometheus").permitAll()
                        .anyRequest().denyAll())
                .oauth2ResourceServer(oauth -> oauth.jwt(jwt -> jwt.jwtAuthenticationConverter(roleConverter())))
                .build();
    }

    @Bean
    Converter<Jwt, ? extends AbstractAuthenticationToken> roleConverter() {
        return jwt -> new JwtAuthenticationToken(jwt, authorities(jwt), operatorName(jwt));
    }

    static String operatorName(Jwt jwt) {
        String name = jwt.getClaimAsString("preferred_username");
        return name == null ? jwt.getSubject() : name;
    }

    static Collection<GrantedAuthority> authorities(Jwt jwt) {
        Object realmAccess = jwt.getClaims().get("realm_access");
        if (!(realmAccess instanceof Map<?, ?> roles) || !(roles.get("roles") instanceof List<?> values)) {
            return List.of();
        }
        return values.stream().filter(String.class::isInstance).map(String.class::cast)
                .map(role -> new SimpleGrantedAuthority("ROLE_" + role.toUpperCase()))
                .map(GrantedAuthority.class::cast).toList();
    }
}
