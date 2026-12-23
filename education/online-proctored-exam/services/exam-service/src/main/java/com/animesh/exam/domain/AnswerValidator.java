// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import java.util.List;

/** Checks an answer against the student's own paper before it is stored. */
final class AnswerValidator {
    static final int MAX_TEXT_LENGTH = 10_000;

    private AnswerValidator() { }

    static void validate(List<ExamDocument.Question> paper, String questionId, Object answer) {
        ExamDocument.Question question = paper.stream().filter(item -> item.id().equals(questionId)).findFirst()
                .orElseThrow(() -> new InvalidRequest("question does not belong to this exam"));
        if (!(answer instanceof String text)) {
            throw new InvalidRequest("answer must be text");
        }
        if (question.isMultipleChoice()) {
            if (!question.options().contains(text)) {
                throw new InvalidRequest("answer is not one of the options");
            }
        } else if (text.length() > MAX_TEXT_LENGTH) {
            throw new InvalidRequest("answer is longer than " + MAX_TEXT_LENGTH + " characters");
        }
    }
}
