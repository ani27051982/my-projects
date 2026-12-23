// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.config;

import java.time.Clock;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;

import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

import dev.animesh.crewops.common.logging.OpenTelemetryLogExport;
import dev.animesh.crewops.common.web.CorrelationIdFilter;

@Configuration(proxyBeanMethods = false)
public class AppConfig {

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
}
