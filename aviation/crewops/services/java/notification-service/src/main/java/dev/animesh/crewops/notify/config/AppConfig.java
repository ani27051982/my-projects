// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import java.time.Clock;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.core.Ordered;

import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

import dev.animesh.crewops.common.logging.OpenTelemetryLogExport;
import dev.animesh.crewops.common.web.CorrelationIdFilter;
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

    /** X-Correlation-Id in, out and in every log line of the request; ahead of Spring Security. */
    @Bean
    FilterRegistrationBean<CorrelationIdFilter> correlationIdFilter() {
        FilterRegistrationBean<CorrelationIdFilter> bean = new FilterRegistrationBean<>(new CorrelationIdFilter());
        bean.setOrder(Ordered.HIGHEST_PRECEDENCE);
        return bean;
    }

    /** OTLP log export (OTEL_EXPORT_ENABLED): Spring Boot builds the SDK, this connects Logback to it. */
    @Bean
    @ConditionalOnProperty(name = "management.logging.export.otlp.enabled", havingValue = "true")
    OpenTelemetryAppender openTelemetryLogAppender(OpenTelemetry openTelemetry) {
        return OpenTelemetryLogExport.attach(openTelemetry);
    }

    /** The channel the relay uses: the real one behind the crew-channel breaker and bulkhead. */
    @Bean
    @Primary
    Channel resilientChannel(SandboxChannel sandbox, CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads) {
        return new ResilientChannel(sandbox, breakers.circuitBreaker(CHANNEL), bulkheads.bulkhead(CHANNEL));
    }
}
