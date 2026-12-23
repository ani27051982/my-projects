// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.logging;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import ch.qos.logback.classic.LoggerContext;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

/**
 * Sends every log event to the OpenTelemetry SDK that Spring Boot builds, which batches them to the
 * Collector over OTLP (management.opentelemetry.logging.export.otlp.endpoint). Spring Boot 4.2 does
 * not attach the Logback appender itself, so the services call {@link #attach(OpenTelemetry)} once
 * their context is ready, and only when log export is switched on (OTEL_EXPORT_ENABLED).
 * MDC entries (trace_id, span_id, correlation_id) and SLF4J key-value pairs become log attributes.
 */
public final class OpenTelemetryLogExport {

    public static final String APPENDER = "OTEL";

    private OpenTelemetryLogExport() {
    }

    /** Adds the appender to the root logger once (idempotent) and connects it to the SDK. */
    public static OpenTelemetryAppender attach(OpenTelemetry openTelemetry) {
        LoggerContext context = (LoggerContext) LoggerFactory.getILoggerFactory();
        ch.qos.logback.classic.Logger root = context.getLogger(Logger.ROOT_LOGGER_NAME);
        OpenTelemetryAppender appender = (OpenTelemetryAppender) root.getAppender(APPENDER);
        if (appender == null) {
            appender = new OpenTelemetryAppender();
            appender.setName(APPENDER);
            appender.setContext(context);
            appender.setCaptureMdcAttributes("*");
            appender.setCaptureKeyValuePairAttributes(true);
            appender.setCaptureExperimentalAttributes(false);
            appender.start();
            root.addAppender(appender);
        }
        appender.setOpenTelemetry(openTelemetry);
        return appender;
    }
}
