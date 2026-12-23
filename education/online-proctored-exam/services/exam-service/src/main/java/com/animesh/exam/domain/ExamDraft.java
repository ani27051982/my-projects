// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import java.time.Instant;
import java.util.List;

/**
 * What an instructor asks for when creating an exam.
 *
 * @param draws    how many questions every student gets from which question bank, besides the fixed ones
 * @param opensAt  the first moment to start, or null for any time
 * @param closesAt the last moment to start, or null; who starts in time gets the whole time
 */
public record ExamDraft(String title, String description, int durationMinutes, int maxAttempts, boolean proctored,
        List<ExamDocument.Question> questions, List<ExamDocument.Draw> draws, boolean shuffleQuestions,
        boolean shuffleOptions, Instant opensAt, Instant closesAt) {
    public ExamDraft {
        questions = questions == null ? List.of() : List.copyOf(questions);
        draws = draws == null ? List.of() : List.copyOf(draws);
    }
}
