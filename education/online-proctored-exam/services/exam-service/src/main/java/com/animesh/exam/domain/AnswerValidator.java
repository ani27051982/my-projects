// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;

/** Checks an answer against the published question before it is stored. */
final class AnswerValidator {
    static final int MAX_TEXT_LENGTH = 10_000;

    private AnswerValidator() { }

    static void validate(ExamDocument exam, String questionId, Object answer) {
        ExamDocument.Question question = exam.findQuestion(questionId)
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
