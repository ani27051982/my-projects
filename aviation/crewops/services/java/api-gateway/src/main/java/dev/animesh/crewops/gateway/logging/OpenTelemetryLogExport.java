// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.logging;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import ch.qos.logback.classic.LoggerContext;
import io.opentelemetry.api.OpenTelemetry;
import io.opentelemetry.instrumentation.logback.appender.v1_0.OpenTelemetryAppender;

/**
 * Connects Logback to the OpenTelemetry SDK that Spring Boot builds, so log events are batched to the
 * Collector over OTLP. Spring Boot 4.2 does not attach the appender itself. The gateway is reactive and
 * does not use crewops-common (a servlet library), hence its own copy of this small class.
 */
public final class OpenTelemetryLogExport {

    public static final String APPENDER = "OTEL";

    private OpenTelemetryLogExport() {
    }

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
