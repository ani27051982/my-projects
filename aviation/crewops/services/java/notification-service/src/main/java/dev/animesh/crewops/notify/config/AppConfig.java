// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.TimeUnit;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.mongodb.autoconfigure.MongoClientSettingsBuilderCustomizer;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.core.Ordered;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.CommonErrorHandler;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.micrometer.core.instrument.MeterRegistry;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.logging.OpenTelemetryLogExport;
import dev.animesh.crewops.common.messaging.ConsumerErrors;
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

    /**
     * A thread for each timer. The usual single one would stand still while the relay waits for a MongoDB that
     * is away, and the live feed needs its heartbeat and its token check all the time.
     */
    @Bean
    ThreadPoolTaskScheduler taskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(3);
        scheduler.setThreadNamePrefix("timer-");
        return scheduler;
    }

    /** A MongoDB that is away is noticed in seconds, whatever MONGO_URI says. */
    @Bean
    MongoClientSettingsBuilderCustomizer mongoTimeout(@Value("${crewops.notify.mongo-timeout:2s}") Duration timeout) {
        return settings -> settings.applyToClusterSettings(
                cluster -> cluster.serverSelectionTimeout(timeout.toMillis(), TimeUnit.MILLISECONDS));
    }

    /** Outages are waited out, unreadable events go to {@code <topic>.dlq}. */
    @Bean
    CommonErrorHandler consumerErrors(KafkaTemplate<String, String> kafka, MeterRegistry meters) {
        return ConsumerErrors.handler(kafka, meters, "notification-service", List.of(),
                Topics.ROSTER_CHANGED, Topics.BRIEFING_READY);
    }

    /** The channel the relay uses: the real one behind the crew-channel breaker and bulkhead. */
    @Bean
    @Primary
    Channel resilientChannel(SandboxChannel sandbox, CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads) {
        return new ResilientChannel(sandbox, breakers.circuitBreaker(CHANNEL), bulkheads.bulkhead(CHANNEL));
    }
}
