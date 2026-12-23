// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import com.github.benmanes.caffeine.cache.Ticker;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.reactive.EnableWebFluxSecurity;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.web.server.SecurityWebFilterChain;
import org.springframework.security.web.server.ServerAuthenticationEntryPoint;

/**
 * With the "prod" profile every API call needs a token with a valid signature, issuer and lifetime. The exam
 * service checks it again, and also the role and the tenant. The web app's own files are public. With neither
 * "prod" nor "local" every API call is refused.
 */
@Configuration
@EnableWebFluxSecurity
class SecurityConfiguration {
    private static final ServerAuthenticationEntryPoint SIGN_IN_FIRST = (exchange, error) ->
            Answers.write(exchange, HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "sign in first");

    @Bean
    Ticker ticker() { return Ticker.systemTicker(); }

    @Bean
    @Profile("prod")
    SecurityWebFilterChain signedTokens(ServerHttpSecurity http) {
        return common(http).authorizeExchange(paths -> paths.pathMatchers("/api/**").authenticated().anyExchange().permitAll())
                .oauth2ResourceServer(oauth -> oauth.authenticationEntryPoint(SIGN_IN_FIRST).jwt(Customizer.withDefaults()))
                .build();
    }

    @Bean
    @Profile("local & !prod")
    SecurityWebFilterChain demoUsers(ServerHttpSecurity http) {
        return common(http).authorizeExchange(paths -> paths.anyExchange().permitAll()).build();
    }

    @Bean
    @Profile("!local & !prod")
    SecurityWebFilterChain nobody(ServerHttpSecurity http) {
        return common(http).authorizeExchange(paths -> paths.pathMatchers("/api/**").denyAll().anyExchange().permitAll()).build();
    }

    private static ServerHttpSecurity common(ServerHttpSecurity http) {
        return http.csrf(ServerHttpSecurity.CsrfSpec::disable)
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                // The web server and the exam service send their own.
                .headers(ServerHttpSecurity.HeaderSpec::disable)
                .exceptionHandling(errors -> errors.authenticationEntryPoint(SIGN_IN_FIRST));
    }
}
