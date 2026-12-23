// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.rules;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;

import org.junit.jupiter.api.Test;

/** Loading a rule set from a classpath stream: success closes it, a missing resource and a failing close are errors. */
class RuleSetResourceTest {

    private static final String MINIMAL = """
            {"rule_set_id":"ops-test","version":3,"report_before_departure_minutes":45,
             "release_after_arrival_minutes":15,"rules":[{"code":"MIN_REST","type":"min_rest","hours":10}]}""";

    @Test
    void aStreamIsParsedAndClosed() {
        AtomicBoolean closed = new AtomicBoolean();
        InputStream in = new FilterInputStream(new ByteArrayInputStream(MINIMAL.getBytes(StandardCharsets.UTF_8))) {
            @Override
            public void close() throws IOException {
                closed.set(true);
                super.close();
            }
        };

        RuleSet rs = RuleSetParser.read(in, "/rules/ops-test.json");

        assertThat(rs.key()).isEqualTo("ops-test:3");
        assertThat(rs.reportBeforeDepartureMinutes()).isEqualTo(45);
        assertThat(rs.rules()).containsExactly(new Rule.MinRest("MIN_REST", 10));
        assertThat(closed).as("stream closed after parsing").isTrue();
    }

    @Test
    void aMissingResourceNamesTheResource() {
        assertThatThrownBy(() -> RuleSetParser.read(RuleSetParser.class.getResourceAsStream("/rules/absent.json"),
                "/rules/absent.json"))
                .isInstanceOf(IllegalStateException.class)
                .hasMessage("missing /rules/absent.json");
    }

    @Test
    void aStreamThatCannotBeClosedIsAnUncheckedIoError() {
        IOException broken = new IOException("device gone");
        InputStream in = new FilterInputStream(new ByteArrayInputStream(MINIMAL.getBytes(StandardCharsets.UTF_8))) {
            @Override
            public void close() throws IOException {
                throw broken;
            }
        };

        assertThatThrownBy(() -> RuleSetParser.read(in, "/rules/ops-test.json"))
                .isInstanceOf(UncheckedIOException.class)
                .hasMessageContaining("cannot read /rules/ops-test.json")
                .hasCause(broken);
    }

    @Test
    void aStreamThatFailsMidReadIsAnUncheckedIoErrorAndIsStillClosed() {
        AtomicBoolean closed = new AtomicBoolean();
        IOException broken = new IOException("connection reset");
        InputStream in = new InputStream() {
            @Override
            public int read() throws IOException {
                throw broken;
            }

            @Override
            public void close() {
                closed.set(true);
            }
        };

        assertThatThrownBy(() -> RuleSetParser.read(in, "/rules/ops-test.json"))
                .isInstanceOf(UncheckedIOException.class)
                .hasCause(broken);
        assertThat(closed).isTrue();
    }
}
