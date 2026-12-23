// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.logging;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

/** OTLP log export, switched on with OTEL_EXPORT_ENABLED like the traces. */
@Configuration(proxyBeanMethods = false)
public class LoggingConfig {

    @Bean
    @ConditionalOnProperty(name = "management.logging.export.otlp.enabled", havingValue = "true")
    OpenTelemetryAppender openTelemetryLogAppender(OpenTelemetry openTelemetry) {
        return OpenTelemetryLogExport.attach(openTelemetry);
    }
}
