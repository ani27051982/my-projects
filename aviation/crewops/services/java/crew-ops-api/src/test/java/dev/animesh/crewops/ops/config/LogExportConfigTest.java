// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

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

/** With OTEL_EXPORT_ENABLED crew-ops-api's log lines reach the OpenTelemetry SDK with their correlation id. */
class LogExportConfigTest {

    @AfterEach
    void detach() {
        LoggerContext context = (LoggerContext) LoggerFactory.getILoggerFactory();
        context.getLogger(org.slf4j.Logger.ROOT_LOGGER_NAME).detachAppender(OpenTelemetryLogExport.APPENDER);
        MDC.clear();
    }

    @Test
    void theAppenderBeanSendsConsoleApiLogLinesToTheSdk() {
        InMemoryLogRecordExporter exporter = InMemoryLogRecordExporter.create();
        try (OpenTelemetrySdk sdk = OpenTelemetrySdk.builder()
                .setLoggerProvider(SdkLoggerProvider.builder()
                        .addLogRecordProcessor(SimpleLogRecordProcessor.create(exporter)).build())
                .build()) {
            var appender = new WebConfig().openTelemetryLogAppender(sdk);
            assertThat(appender.isStarted()).isTrue();
            assertThat(OpenTelemetryLogExport.attach(sdk)).as("one appender per JVM").isSameAs(appender);

            MDC.put("correlation_id", "corr-ops-1");
            LoggerFactory.getLogger("crewops.ops").atInfo().addKeyValue("scenario_id", "sc-9").log("scenario approved");

            assertThat(exporter.getFinishedLogRecordItems()).anySatisfy(r -> {
                assertThat(r.getBodyValue().asString()).isEqualTo("scenario approved");
                assertThat(r.getAttributes().get(AttributeKey.stringKey("correlation_id"))).isEqualTo("corr-ops-1");
                assertThat(r.getAttributes().get(AttributeKey.stringKey("scenario_id"))).isEqualTo("sc-9");
            });
        }
    }
}
