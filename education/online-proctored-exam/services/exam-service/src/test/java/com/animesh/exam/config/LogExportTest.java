// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import static org.assertj.core.api.Assertions.assertThat;

import io.opentelemetry.api.OpenTelemetry;
import org.junit.jupiter.api.Test;

class LogExportTest {
    @Test
    void logsAreSentOnceTheExporterExists() {
        LogExport export = new LogExport(OpenTelemetry.noop());
        assertThat(export.isRunning()).isFalse();
        export.start();
        assertThat(export.isRunning()).isTrue();
        export.stop();
        assertThat(export.isRunning()).isFalse();
    }
}
