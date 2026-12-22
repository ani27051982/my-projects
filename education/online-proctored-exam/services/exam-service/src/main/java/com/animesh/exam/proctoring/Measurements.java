// Author: Animesh Kumar Dubey
package com.animesh.exam.proctoring;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import java.util.List;
import java.util.Set;
import java.util.function.ToDoubleFunction;
import org.springframework.data.mongodb.core.mapping.Field;

/** The numbers measured in one window. Pictures, sound and typed keys stay on the student's device. */
public record Measurements(
        @Field("duration_seconds") double durationSeconds,
        @Field("focus_loss_count") int focusLossCount,
        @Field("focus_away_seconds") double focusAwaySeconds,
        @Field("fullscreen_exit_count") int fullscreenExitCount,
        @Field("paste_count") int pasteCount,
        @Field("network_drop_count") int networkDropCount,
        @Field("camera_seconds") double cameraSeconds,
        @Field("face_missing_seconds") double faceMissingSeconds,
        @Field("multiple_faces_seconds") double multipleFacesSeconds,
        @Field("gaze_away_seconds") double gazeAwaySeconds,
        @Field("low_light_seconds") double lowLightSeconds,
        @Field("microphone_seconds") double microphoneSeconds,
        @Field("voice_seconds") double voiceSeconds,
        @Field("typing_seconds") double typingSeconds,
        @Field("typing_rhythm_shift") double typingRhythmShift) {
    static final int MAX_COUNT = 100;
    static final double MAX_RHYTHM_SHIFT = 10;

    /** Field name in the database and in events, with its value. Sums over a session use the same names. */
    record Summed(String field, ToDoubleFunction<Measurements> value) { }

    static final List<Summed> COUNTS = List.of(
            new Summed("focus_loss_count", Measurements::focusLossCount),
            new Summed("fullscreen_exit_count", Measurements::fullscreenExitCount),
            new Summed("paste_count", Measurements::pasteCount),
            new Summed("network_drop_count", Measurements::networkDropCount));

    static final List<Summed> SECONDS = List.of(
            new Summed("focus_away_seconds", Measurements::focusAwaySeconds),
            new Summed("camera_seconds", Measurements::cameraSeconds),
            new Summed("face_missing_seconds", Measurements::faceMissingSeconds),
            new Summed("multiple_faces_seconds", Measurements::multipleFacesSeconds),
            new Summed("gaze_away_seconds", Measurements::gazeAwaySeconds),
            new Summed("low_light_seconds", Measurements::lowLightSeconds),
            new Summed("microphone_seconds", Measurements::microphoneSeconds),
            new Summed("voice_seconds", Measurements::voiceSeconds),
            new Summed("typing_seconds", Measurements::typingSeconds));

    void validate() {
        if (!(durationSeconds >= 1 && durationSeconds <= 60)) {
            throw new InvalidRequest("duration_seconds must be between 1 and 60");
        }
        COUNTS.forEach(count -> requireRange(count.field(), count.value().applyAsDouble(this), MAX_COUNT));
        SECONDS.forEach(seconds -> requireRange(seconds.field(), seconds.value().applyAsDouble(this), durationSeconds));
        requireRange("typing_rhythm_shift", typingRhythmShift, MAX_RHYTHM_SHIFT);
    }

    /** Also refuses NaN, because every comparison with it is false. */
    private static void requireRange(String field, double value, double max) {
        if (!(value >= 0 && value <= max)) throw new InvalidRequest(field + " must be between 0 and " + max);
    }

    /** Drops what the student declined or an accommodation switched off, whatever the browser sent. */
    Measurements keepOnly(Set<ProctorSignal> active) {
        boolean camera = active.contains(ProctorSignal.CAMERA);
        boolean microphone = active.contains(ProctorSignal.MICROPHONE);
        boolean keystrokes = active.contains(ProctorSignal.KEYSTROKES);
        return new Measurements(durationSeconds, focusLossCount, focusAwaySeconds, fullscreenExitCount, pasteCount,
                networkDropCount, camera ? cameraSeconds : 0, camera ? faceMissingSeconds : 0,
                camera ? multipleFacesSeconds : 0, camera ? gazeAwaySeconds : 0, camera ? lowLightSeconds : 0,
                microphone ? microphoneSeconds : 0, microphone ? voiceSeconds : 0,
                keystrokes ? typingSeconds : 0, keystrokes ? typingRhythmShift : 0);
    }
}
