// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.ops.config.OpsProperties;

/** Fans scenario and briefing updates out to the consoles over server-sent events. */
@Component
public class ScenarioStream {

    private final List<SseEmitter> emitters = new CopyOnWriteArrayList<>();
    private final OpsProperties props;

    public ScenarioStream(OpsProperties props, MeterRegistry meters) {
        this.props = props;
        meters.gaugeCollectionSize("crewops.sse.subscribers", List.of(), emitters);
    }

    public SseEmitter subscribe() {
        SseEmitter emitter = new SseEmitter(props.sseTimeout().toMillis());
        emitters.add(emitter);
        emitter.onCompletion(() -> emitters.remove(emitter));
        emitter.onTimeout(() -> emitters.remove(emitter));
        emitter.onError(e -> emitters.remove(emitter));
        return emitter;
    }

    public void publish(String eventName, Object data) {
        for (SseEmitter emitter : emitters) {
            try {
                emitter.send(SseEmitter.event().name(eventName).data(data, MediaType.APPLICATION_JSON));
            } catch (IOException | IllegalStateException e) {
                emitters.remove(emitter);
            }
        }
    }

    public int subscribers() {
        return emitters.size();
    }
}
