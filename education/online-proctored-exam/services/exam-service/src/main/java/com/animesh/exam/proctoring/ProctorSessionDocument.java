// Author: Animesh Kumar Dubey
package com.animesh.exam.proctoring;

import com.animesh.exam.domain.AttemptDocument;
import java.time.Instant;
import java.util.EnumSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.Indexed;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

/** What the student agreed to for one attempt, and the running totals of what was measured. */
@Document("proctor_sessions")
public class ProctorSessionDocument {
    @Id private String attemptId;
    @Field("tenant_id") private String tenantId;
    @Field("exam_id") private String examId;
    @Field("notice_version") private String noticeVersion;
    private boolean camera;
    private boolean microphone;
    private boolean keystrokes;
    private boolean withdrawn;
    @Field("disabled_signals") private List<ProctorSignal> disabledSignals = List.of();
    @Field("created_at") private Instant createdAt;
    @Field("consented_at") private Instant consentedAt;
    @Field("windows_received") private int windowsReceived;
    /** Sums under the names in Measurements, plus observed_seconds and the highest typing_rhythm_shift. */
    private Map<String, Double> totals = new LinkedHashMap<>();
    @Indexed(name = "delete_after_ttl", expireAfter = "0s")
    @Field("delete_after") private Instant deleteAfter;

    protected ProctorSessionDocument() { }

    ProctorSessionDocument(AttemptDocument attempt, Instant now, Instant deleteAfter) {
        this.attemptId = attempt.getId();
        this.tenantId = attempt.getTenantId();
        this.examId = attempt.getExamId();
        this.createdAt = now;
        this.deleteAfter = deleteAfter;
    }

    /** The student chooses again, so what the accommodation switches off is taken as it is now. */
    void consent(Consent consent, List<ProctorSignal> disabledSignals, Instant now) {
        this.disabledSignals = List.copyOf(disabledSignals);
        this.noticeVersion = consent.noticeVersion();
        this.camera = consent.camera();
        this.microphone = consent.microphone();
        this.keystrokes = consent.keystrokes();
        this.withdrawn = false;
        this.consentedAt = now;
    }

    void withdraw() { this.withdrawn = true; }

    /** Only ever switches off: nothing is measured again until the student has chosen again. */
    void switchOff(List<ProctorSignal> signals) {
        Set<ProctorSignal> off = EnumSet.noneOf(ProctorSignal.class);
        off.addAll(disabledSignals);
        off.addAll(signals);
        this.disabledSignals = List.copyOf(off);
    }

    public Set<ProctorSignal> activeSignals() {
        Set<ProctorSignal> active = EnumSet.of(ProctorSignal.BROWSER);
        if (withdrawn) return active;
        if (camera) active.add(ProctorSignal.CAMERA);
        if (microphone) active.add(ProctorSignal.MICROPHONE);
        if (keystrokes) active.add(ProctorSignal.KEYSTROKES);
        disabledSignals.forEach(active::remove);
        return active;
    }

    double total(String field) { return totals.getOrDefault(field, 0.0); }

    List<ProctorSignal> getDisabledSignals() { return disabledSignals; }
    public String getAttemptId() { return attemptId; }
    public String getTenantId() { return tenantId; }
    public String getExamId() { return examId; }
    public String getNoticeVersion() { return noticeVersion; }
    public boolean isCamera() { return camera; }
    public boolean isMicrophone() { return microphone; }
    public boolean isKeystrokes() { return keystrokes; }
    public boolean isWithdrawn() { return withdrawn; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getConsentedAt() { return consentedAt; }
    public int getWindowsReceived() { return windowsReceived; }
    public Instant getDeleteAfter() { return deleteAfter; }

    /** One yes or no for each optional signal. */
    public record Consent(String noticeVersion, boolean camera, boolean microphone, boolean keystrokes) { }
}
