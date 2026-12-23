// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.logging;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;

import ch.qos.logback.classic.LoggerContext;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.sdk.OpenTelemetrySdk;
import io.opentelemetry.sdk.logs.SdkLoggerProvider;
import io.opentelemetry.sdk.logs.export.SimpleLogRecordProcessor;
import io.opentelemetry.sdk.testing.exporter.InMemoryLogRecordExporter;

class OpenTelemetryLogExportTest {

    @AfterEach
    void detach() {
        LoggerContext context = (LoggerContext) LoggerFactory.getILoggerFactory();
        context.getLogger(org.slf4j.Logger.ROOT_LOGGER_NAME).detachAppender(OpenTelemetryLogExport.APPENDER);
    }

    @Test
    void theAccessLineReachesTheCollectorWithItsCorrelationId() {
        InMemoryLogRecordExporter exporter = InMemoryLogRecordExporter.create();
        try (OpenTelemetrySdk sdk = OpenTelemetrySdk.builder()
                .setLoggerProvider(SdkLoggerProvider.builder()
                        .addLogRecordProcessor(SimpleLogRecordProcessor.create(exporter)).build())
                .build()) {
            var appender = new LoggingConfig().openTelemetryLogAppender(sdk);
            assertThat(OpenTelemetryLogExport.attach(sdk)).isSameAs(appender);

            LoggerFactory.getLogger("crewops.gateway.access").atInfo().addKeyValue("correlation_id", "c-9")
                    .log("GET /api/v1/risks status=200");

            assertThat(exporter.getFinishedLogRecordItems())
                    .anySatisfy(r -> assertThat(r.getAttributes().get(AttributeKey.stringKey("correlation_id")))
                            .isEqualTo("c-9"));
        }
    }
}
