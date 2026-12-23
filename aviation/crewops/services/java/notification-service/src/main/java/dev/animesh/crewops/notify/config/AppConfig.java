// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import java.time.Clock;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;

import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;

import dev.animesh.crewops.notify.channel.Channel;
import dev.animesh.crewops.notify.channel.ResilientChannel;
import dev.animesh.crewops.notify.channel.SandboxChannel;

@Configuration(proxyBeanMethods = false)
public class AppConfig {

    public static final String CHANNEL = "crew-channel";

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    /** The channel the relay uses: the real one behind the crew-channel breaker and bulkhead. */
    @Bean
    @Primary
    Channel resilientChannel(SandboxChannel sandbox, CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads) {
        return new ResilientChannel(sandbox, breakers.circuitBreaker(CHANNEL), bulkheads.bulkhead(CHANNEL));
    }
}
