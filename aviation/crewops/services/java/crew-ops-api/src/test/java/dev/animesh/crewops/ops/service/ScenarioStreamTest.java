// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.ops.config.OpsProperties;

/** SSE fan-out: a console whose stream has ended is dropped on the next publish, the others keep receiving. */
class ScenarioStreamTest {

    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();

    private ScenarioStream stream() {
        OpsProperties props = mock(OpsProperties.class);
        when(props.sseTimeout()).thenReturn(Duration.ofMinutes(5));
        return new ScenarioStream(props, meters);
    }

    @Test
    void anEndedStreamIsDroppedOnPublishAndTheGaugeFollows() {
        ScenarioStream stream = stream();
        SseEmitter live = stream.subscribe();
        SseEmitter gone = stream.subscribe();
        assertThat(stream.subscribers()).isEqualTo(2);
        assertThat(meters.get("crewops.sse.subscribers").gauge().value()).isEqualTo(2);

        gone.complete();
        stream.publish("scenario", Map.of("scenario_id", "sc-1"));

        assertThat(stream.subscribers()).isEqualTo(1);
        assertThat(meters.get("crewops.sse.subscribers").gauge().value()).isEqualTo(1);

        stream.publish("briefing", Map.of("briefing_id", "b-1"));
        assertThat(stream.subscribers()).as("the live console is kept").isEqualTo(1);
        live.complete();
    }

    @Test
    void publishingWithNoConsolesIsHarmless() {
        ScenarioStream stream = stream();
        stream.publish("scenario", Map.of("scenario_id", "sc-1"));
        assertThat(stream.subscribers()).isZero();
    }
}
