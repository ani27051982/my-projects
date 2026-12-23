// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.logging;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;

import ch.qos.logback.classic.LoggerContext;
import io.opentelemetry.api.common.AttributeKey;
import io.opentelemetry.sdk.OpenTelemetrySdk;
import io.opentelemetry.sdk.logs.SdkLoggerProvider;
import io.opentelemetry.sdk.logs.data.LogRecordData;
import io.opentelemetry.sdk.logs.export.SimpleLogRecordProcessor;
import io.opentelemetry.sdk.testing.exporter.InMemoryLogRecordExporter;

class OpenTelemetryLogExportTest {

    @AfterEach
    void detach() {
        LoggerContext context = (LoggerContext) LoggerFactory.getILoggerFactory();
        context.getLogger(org.slf4j.Logger.ROOT_LOGGER_NAME).detachAppender(OpenTelemetryLogExport.APPENDER);
        MDC.clear();
    }

    @Test
    void logLinesReachTheSdkWithTheirMdcAndKeyValuePairs() {
        InMemoryLogRecordExporter exporter = InMemoryLogRecordExporter.create();
        try (OpenTelemetrySdk sdk = OpenTelemetrySdk.builder()
                .setLoggerProvider(SdkLoggerProvider.builder()
                        .addLogRecordProcessor(SimpleLogRecordProcessor.create(exporter)).build())
                .build()) {
            var first = OpenTelemetryLogExport.attach(sdk);
            assertThat(OpenTelemetryLogExport.attach(sdk)).as("attached once").isSameAs(first);

            MDC.put("correlation_id", "corr-1");
            LoggerFactory.getLogger("crewops.test").atInfo().addKeyValue("scenario_id", "sc-1")
                    .log("scenario approved");

            LogRecordData record = exporter.getFinishedLogRecordItems().stream()
                    .filter(r -> r.getBodyValue() != null && r.getBodyValue().asString().equals("scenario approved"))
                    .findFirst().orElseThrow();
            assertThat(record.getAttributes().get(AttributeKey.stringKey("correlation_id"))).isEqualTo("corr-1");
            assertThat(record.getAttributes().get(AttributeKey.stringKey("scenario_id"))).isEqualTo("sc-1");
        }
    }
}
