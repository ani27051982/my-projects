// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.oauth2.jwt.JwtValidators;
import org.springframework.security.oauth2.jwt.NimbusReactiveJwtDecoder;
import org.springframework.security.oauth2.jwt.ReactiveJwtDecoder;
import org.springframework.security.oauth2.jwt.ReactiveJwtDecoders;
import org.springframework.security.oauth2.jwt.SupplierReactiveJwtDecoder;
import org.springframework.security.oauth2.server.resource.web.server.authentication.ServerBearerTokenAuthenticationConverter;
import org.springframework.security.web.server.SecurityWebFilterChain;
import org.springframework.security.web.server.context.NoOpServerSecurityContextRepository;
import org.springframework.web.server.ServerWebExchange;

import reactor.core.publisher.Mono;

/**
 * The edge token check. Every request needs a valid Keycloak JWT (signature, expiry, issuer) except
 * health probes and the Prometheus scrape; a missing or bad token gets 401 here and never reaches a
 * service. Roles are not checked at the edge: each service still validates the token and its roles.
 */
@Configuration(proxyBeanMethods = false)
public class SecurityConfig {

    @Bean
    SecurityWebFilterChain securityWebFilterChain(ServerHttpSecurity http, GatewayProperties props) {
        return http.csrf(ServerHttpSecurity.CsrfSpec::disable)
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                .logout(ServerHttpSecurity.LogoutSpec::disable)
                .securityContextRepository(NoOpServerSecurityContextRepository.getInstance())
                .authorizeExchange(a -> a
                        .pathMatchers("/actuator/health", "/actuator/health/**", "/actuator/prometheus").permitAll()
                        .anyExchange().authenticated())
                .oauth2ResourceServer(o -> o
                        .bearerTokenConverter(new PathAwareBearerConverter(props))
                        .jwt(Customizer.withDefaults()))
                .build();
    }

    /** Keys from the JWKS URI when one is set, otherwise from the issuer's discovery document on first use. */
    @Bean
    ReactiveJwtDecoder jwtDecoder(GatewayProperties props) {
        String issuer = props.oidc().issuerUri();
        String jwks = props.oidc().jwkSetUri();
        if (jwks != null && !jwks.isBlank()) {
            NimbusReactiveJwtDecoder decoder = NimbusReactiveJwtDecoder.withJwkSetUri(jwks).build();
            decoder.setJwtValidator(JwtValidators.createDefaultWithIssuer(issuer));
            return decoder;
        }
        return new SupplierReactiveJwtDecoder(() -> ReactiveJwtDecoders.fromIssuerLocation(issuer));
    }

    /** Reads the Authorization header everywhere, and also ?access_token= on the WebSocket paths. */
    static final class PathAwareBearerConverter extends ServerBearerTokenAuthenticationConverter {

        private final ServerBearerTokenAuthenticationConverter withQuery = new ServerBearerTokenAuthenticationConverter();
        private final GatewayProperties props;

        PathAwareBearerConverter(GatewayProperties props) {
            this.props = props;
            withQuery.setAllowUriQueryParameter(true);
        }

        @Override
        public Mono<org.springframework.security.core.Authentication> convert(ServerWebExchange exchange) {
            String path = exchange.getRequest().getPath().pathWithinApplication().value();
            boolean query = props.queryTokenPaths().stream().anyMatch(path::startsWith);
            return query ? withQuery.convert(exchange) : super.convert(exchange);
        }
    }
}
