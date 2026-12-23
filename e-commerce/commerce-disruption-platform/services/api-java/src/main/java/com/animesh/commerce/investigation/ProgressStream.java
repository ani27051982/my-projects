// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import com.animesh.commerce.investigation.Investigation.Status;
import java.io.IOException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

/**
 * Sends the steps of one investigation to a browser as server-sent events. It reads them from the
 * database, so any replica can serve the stream whichever one received the step, and a client that lost
 * its connection continues after the last step it saw.
 */
@Component
public class ProgressStream {
    /** Proxies close a silent connection, so an empty line goes out now and then. */
    private static final Duration QUIET = Duration.ofSeconds(15);
    private final InvestigationRepository investigations;
    private final InvestigationStepRepository steps;
    private final InvestigationProperties settings;
    private final Clock clock;

    public ProgressStream(InvestigationRepository investigations, InvestigationStepRepository steps,
                          InvestigationProperties settings, Clock clock) {
        this.investigations = investigations;
        this.steps = steps;
        this.settings = settings;
        this.clock = clock;
    }

    /** Starts after step {@code after} and ends with a "finished" event. */
    public SseEmitter open(String investigationId, int after) {
        // An investigation always ends before this limit.
        SseEmitter emitter = new SseEmitter(settings.expireAfter().plusMinutes(2).toMillis());
        Thread.startVirtualThread(() -> {
            try {
                follow(emitter, investigationId, after);
                emitter.complete();
            } catch (IOException | IllegalStateException gone) {
                // The browser closed the stream.
            } catch (InterruptedException | RuntimeException error) {
                emitter.completeWithError(error);
            }
        });
        return emitter;
    }

    void follow(SseEmitter emitter, String investigationId, int after) throws IOException, InterruptedException {
        int last = after;
        Instant sent = clock.instant();
        while (true) {
            // The status is read before the steps, so no step can slip in behind the last look.
            Status status = investigations.findById(investigationId).map(Investigation::getStatus).orElse(Status.FAILED);
            for (InvestigationStep step : steps.after(investigationId, last)) {
                emitter.send(SseEmitter.event().id(String.valueOf(step.getSeq())).name("step")
                        .data(StepView.from(step), MediaType.APPLICATION_JSON));
                last = step.getSeq();
                sent = clock.instant();
            }
            if (!status.open()) {
                emitter.send(SseEmitter.event().name("finished").data(status.name()));
                return;
            }
            if (Duration.between(sent, clock.instant()).compareTo(QUIET) > 0) {
                emitter.send(SseEmitter.event().comment("still working"));
                sent = clock.instant();
            }
            Thread.sleep(settings.streamPoll());
        }
    }

    public record StepView(int seq, String agent, String kind, String text, Instant at) {
        static StepView from(InvestigationStep step) {
            return new StepView(step.getSeq(), step.getAgent(), step.getKind(), step.getText(), step.getCreatedAt());
        }
    }
}
