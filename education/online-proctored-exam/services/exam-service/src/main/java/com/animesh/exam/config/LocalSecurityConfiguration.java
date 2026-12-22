// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;

/**
 * For your own computer only: the caller is whoever the identity headers say. With neither the
 * "local" nor the "prod" profile, Spring Boot's default applies and every API call is refused.
 */
@Configuration
@Profile("local & !prod")
public class LocalSecurityConfiguration {
    @Bean
    SecurityFilterChain localSecurity(HttpSecurity http) throws Exception {
        return http.csrf(AbstractHttpConfigurer::disable)
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(requests -> requests.anyRequest().permitAll())
                .build();
    }
}
