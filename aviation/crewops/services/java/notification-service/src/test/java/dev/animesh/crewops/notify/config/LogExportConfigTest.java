// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;

import ch.qos.logback.classic.LoggerContext;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.sdk.OpenTelemetrySdk;
import io.opentelemetry.sdk.logs.SdkLoggerProvider;
import io.opentelemetry.sdk.logs.export.SimpleLogRecordProcessor;
import io.opentelemetry.sdk.testing.exporter.InMemoryLogRecordExporter;

import dev.animesh.crewops.common.logging.OpenTelemetryLogExport;

/** With OTEL_EXPORT_ENABLED the notification service's log lines reach the OpenTelemetry SDK with their correlation id. */
class LogExportConfigTest {

    @AfterEach
    void detach() {
        LoggerContext context = (LoggerContext) LoggerFactory.getILoggerFactory();
        context.getLogger(org.slf4j.Logger.ROOT_LOGGER_NAME).detachAppender(OpenTelemetryLogExport.APPENDER);
        MDC.clear();
    }

    @Test
    void theAppenderBeanSendsNotificationLogLinesToTheSdk() {
        InMemoryLogRecordExporter exporter = InMemoryLogRecordExporter.create();
        try (OpenTelemetrySdk sdk = OpenTelemetrySdk.builder()
                .setLoggerProvider(SdkLoggerProvider.builder()
                        .addLogRecordProcessor(SimpleLogRecordProcessor.create(exporter)).build())
                .build()) {
            var appender = new AppConfig().openTelemetryLogAppender(sdk);
            assertThat(appender.isStarted()).isTrue();
            assertThat(OpenTelemetryLogExport.attach(sdk)).as("one appender per JVM").isSameAs(appender);

            MDC.put("correlation_id", "corr-notify-1");
            LoggerFactory.getLogger("crewops.notify").atInfo().addKeyValue("message_id", "m-9").log("crew message delivered");

            assertThat(exporter.getFinishedLogRecordItems()).anySatisfy(r -> {
                assertThat(r.getBodyValue().asString()).isEqualTo("crew message delivered");
                assertThat(r.getAttributes().get(AttributeKey.stringKey("correlation_id"))).isEqualTo("corr-notify-1");
                assertThat(r.getAttributes().get(AttributeKey.stringKey("message_id"))).isEqualTo("m-9");
            });
        }
    }
}
