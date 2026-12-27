// Author: Animesh Kumar Dubey
package com.animesh.exam.api;

import com.animesh.exam.proctoring.Measurements;
import com.animesh.exam.proctoring.ProctorSessionDocument;
import com.animesh.exam.proctoring.ProctorSignal;
import com.animesh.exam.proctoring.ProctorWindowDocument;
import com.animesh.exam.proctoring.ProctoringNotice;
import com.animesh.exam.proctoring.ProctoringService;
import com.animesh.exam.support.Caller;
import com.animesh.exam.support.TransactionRetry;
import com.fasterxml.jackson.annotation.JsonUnwrapped;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import java.time.Instant;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/v1")
public class ProctoringController {
    private final ProctoringService proctoring;
    private final TransactionRetry retry;

    public ProctoringController(ProctoringService proctoring, TransactionRetry retry) {
        this.proctoring = proctoring;
        this.retry = retry;
    }

    @GetMapping("/proctoring/notice")
    public ProctoringNotice notice(Caller caller) { return proctoring.notice(); }

    @PutMapping("/attempts/{attemptId}/proctor/consent")
    public SessionResponse consent(Caller caller, @PathVariable String attemptId, @Valid @RequestBody ConsentRequest request) {
        caller.requireStudent();
        return SessionResponse.from(retry.execute(() -> proctoring.consent(attemptId, caller,
                new ProctorSessionDocument.Consent(request.noticeVersion(), request.camera(), request.microphone(), request.keystrokes()))));
    }

    @DeleteMapping("/attempts/{attemptId}/proctor/consent")
    public SessionResponse withdraw(Caller caller, @PathVariable String attemptId) {
        caller.requireStudent();
        return SessionResponse.from(retry.execute(() -> proctoring.withdraw(attemptId, caller)));
    }

    @GetMapping("/attempts/{attemptId}/proctor")
    public SessionResponse session(Caller caller, @PathVariable String attemptId) {
        caller.requireStudent();
        return SessionResponse.from(proctoring.session(attemptId, caller));
    }

    @PostMapping("/attempts/{attemptId}/proctor/windows")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public WindowTaken receive(Caller caller, @PathVariable String attemptId, @Valid @RequestBody WindowRequest request) {
        caller.requireStudent();
        return new WindowTaken(List.copyOf(retry.execute(() ->
                proctoring.receive(attemptId, caller, request.sequence(), request.startedAt(), request.measurements()))));
    }

    /** No default for a missing choice: silence is not consent. */
    public record ConsentRequest(@NotBlank String noticeVersion, @NotNull Boolean camera, @NotNull Boolean microphone,
            @NotNull Boolean keystrokes) { }

    public record WindowRequest(@NotNull @Min(1) @Max(100_000) Integer sequence, @NotNull Instant startedAt,
            @JsonUnwrapped @NotNull Measurements measurements) { }

    /** What may still be measured, so that the browser stops a sensor that was switched off meanwhile. */
    public record WindowTaken(List<ProctorSignal> activeSignals) { }

    public record SessionResponse(String attemptId, String noticeVersion, boolean camera, boolean microphone,
            boolean keystrokes, boolean withdrawn, List<ProctorSignal> activeSignals, int windowsReceived, Instant consentedAt) {
        static SessionResponse from(ProctorSessionDocument session) {
            return new SessionResponse(session.getAttemptId(), session.getNoticeVersion(), session.isCamera(),
                    session.isMicrophone(), session.isKeystrokes(), session.isWithdrawn(),
                    List.copyOf(session.activeSignals()), session.getWindowsReceived(), session.getConsentedAt());
        }
    }

    public record WindowResponse(int sequence, Instant startedAt, @JsonUnwrapped Measurements measurements) {
        static WindowResponse from(ProctorWindowDocument window) {
            return new WindowResponse(window.getSequence(), window.getStartedAt(), window.getMeasurements());
        }
    }
}
