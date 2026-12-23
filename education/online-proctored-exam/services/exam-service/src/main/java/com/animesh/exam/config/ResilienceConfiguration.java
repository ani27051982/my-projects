// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import io.github.resilience4j.micrometer.tagged.TaggedBulkheadMetrics;
import io.github.resilience4j.micrometer.tagged.TaggedCircuitBreakerMetrics;
import io.micrometer.core.instrument.binder.MeterBinder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** The state of every breaker and bulkhead is a metric, which the alerts watch. */
@Configuration
public class ResilienceConfiguration {
    @Bean
    CircuitBreakerRegistry circuitBreakers() { return CircuitBreakerRegistry.ofDefaults(); }

    @Bean
    BulkheadRegistry bulkheads() { return BulkheadRegistry.ofDefaults(); }

    @Bean
    MeterBinder breakerMetrics(CircuitBreakerRegistry breakers) {
        return TaggedCircuitBreakerMetrics.ofCircuitBreakerRegistry(breakers);
    }

    @Bean
    MeterBinder bulkheadMetrics(BulkheadRegistry bulkheads) {
        return TaggedBulkheadMetrics.ofBulkheadRegistry(bulkheads);
    }
}
