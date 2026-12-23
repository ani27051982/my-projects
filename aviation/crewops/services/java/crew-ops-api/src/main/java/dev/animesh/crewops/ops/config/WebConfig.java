// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;

import io.micrometer.core.instrument.MeterRegistry;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

import dev.animesh.crewops.common.logging.OpenTelemetryLogExport;
import dev.animesh.crewops.common.web.CorrelationIdFilter;
import dev.animesh.crewops.ops.web.LoadShedFilter;

/**
 * Servlet filters ahead of Spring Security (order -100): the correlation id first, so even a 401 or a
 * shed request carries it and logs it, then the load shedder, so an overloaded replica refuses cheap
 * reads before it spends time on token checks. Also attaches the OpenTelemetry log appender when log
 * export is on.
 */
@Configuration(proxyBeanMethods = false)
public class WebConfig {

    @Bean
    FilterRegistrationBean<CorrelationIdFilter> correlationIdFilter() {
        FilterRegistrationBean<CorrelationIdFilter> bean = new FilterRegistrationBean<>(new CorrelationIdFilter());
        bean.setOrder(Ordered.HIGHEST_PRECEDENCE);
        return bean;
    }

    @Bean
    LoadShedFilter loadShedFilter(OpsProperties props, MeterRegistry meters) {
        return new LoadShedFilter(props.loadShed(), meters);
    }

    @Bean
    FilterRegistrationBean<LoadShedFilter> loadShedRegistration(LoadShedFilter filter) {
        FilterRegistrationBean<LoadShedFilter> bean = new FilterRegistrationBean<>(filter);
        bean.setOrder(Ordered.HIGHEST_PRECEDENCE + 10);
        return bean;
    }

    /** OTLP log export (OTEL_EXPORT_ENABLED): Spring Boot builds the SDK, this connects Logback to it. */
    @Bean
    @ConditionalOnProperty(name = "management.logging.export.otlp.enabled", havingValue = "true")
    OpenTelemetryAppender openTelemetryLogAppender(OpenTelemetry openTelemetry) {
        return OpenTelemetryLogExport.attach(openTelemetry);
    }
}
