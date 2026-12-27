// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import com.animesh.commerce.casework.DisruptionCase;
import com.animesh.commerce.investigation.Investigation.Status;
import com.animesh.commerce.outbox.OutboxWriter;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/** Starts investigations, stores what the workers report, and ends the ones nobody answered. */
@Service
@EnableConfigurationProperties(InvestigationProperties.class)
public class InvestigationService {
    private static final Logger LOG = LoggerFactory.getLogger(InvestigationService.class);
    static final String TIMED_OUT = "TIMED_OUT";
    private final InvestigationRepository investigations;
    private final InvestigationStepRepository steps;
    private final OutboxWriter outbox;
    private final ObjectMapper json;
    private final InvestigationProperties settings;
    private final Clock clock;
    private final Counter expired;

    public InvestigationService(InvestigationRepository investigations, InvestigationStepRepository steps,
                                OutboxWriter outbox, ObjectMapper json, InvestigationProperties settings, Clock clock,
                                MeterRegistry meters) {
        this.investigations = investigations;
        this.steps = steps;
        this.outbox = outbox;
        this.json = json;
        this.settings = settings;
        this.clock = clock;
        this.expired = Counter.builder("commerce.investigations.expired")
                .description("Investigations that ended because no result came in time").register(meters);
    }

    /**
     * Saves the investigation and the message for the workers together.
     *
     * @throws AlreadyRunningException the case has an investigation that is not finished yet
     */
    @Transactional
    public Investigation start(DisruptionCase item, Map<String, Object> request, String subject) {
        Instant now = clock.instant();
        Instant deadline = now.plus(settings.expireAfter());
        Investigation started = new Investigation("inv-" + UUID.randomUUID(), item.getId(), item.getTenantId(),
                json.writeValueAsString(request), subject, now, deadline);
        try {
            investigations.saveAndFlush(started);
        } catch (DataIntegrityViolationException running) {
            throw new AlreadyRunningException();
        }
        outbox.add(started.getId(), InvestigationMessages.REQUESTS, item.getId(), new InvestigationMessages.Request(1,
                started.getId(), item.getTenantId(), deadline.toString(), request));
        return started;
    }

    /** Stores one step. Steps of a finished or unknown investigation are dropped. */
    @Transactional
    public void progress(InvestigationMessages.Progress step) {
        investigations.findById(step.investigationId()).filter(run -> run.getStatus().open()).ifPresent(run -> {
            if (run.getStatus() == Status.QUEUED) run.running();
            steps.save(new InvestigationStep(run.getId(), step.seq(), step.agent(), step.kind(), step.text(),
                    clock.instant()));
        });
    }

    /**
     * Stores the result once. A repeat changes nothing. The workers stop at the deadline, so an analysis for
     * an investigation that has timed out was ready in time and only waited, for example for the database. It
     * still counts, unless the case has a newer investigation.
     */
    @Transactional
    public void apply(InvestigationMessages.Result result) {
        Investigation run = investigations.findById(result.investigationId()).orElse(null);
        Status status = Status.valueOf(result.status());
        boolean failed = status == Status.FAILED || result.analysis() == null || !result.analysis().isObject();
        if (run == null || !run.getStatus().open() && (failed || !timedOutAndNewest(run))) {
            LOG.info("Dropped a result for investigation {}, which is not running", result.investigationId());
            return;
        }
        if (failed) {
            run.failed(result.errorCode() == null ? "NO_RESULT" : result.errorCode(), result.modelCalls(), clock.instant());
        } else {
            run.finished(status, json.writeValueAsString(result.analysis()), result.modelCalls(), clock.instant());
        }
    }

    private boolean timedOutAndNewest(Investigation run) {
        return TIMED_OUT.equals(run.getErrorCode()) && !investigations
                .existsByTenantIdAndCaseIdAndCreatedAtAfter(run.getTenantId(), run.getCaseId(), run.getCreatedAt());
    }

    /** Fails every investigation whose time is up, so that the analyst can start again. */
    @Transactional
    public int expire() {
        List<String> late = investigations.expired(clock.instant());
        investigations.findAllById(late).forEach(run -> run.failed(TIMED_OUT, 0, clock.instant()));
        expired.increment(late.size());
        return late.size();
    }

    /** Mapped to 409 INVESTIGATION_RUNNING. */
    public static class AlreadyRunningException extends RuntimeException { }
}
