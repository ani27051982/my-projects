// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** What must be true of the questions of an exam or a bank. */
final class QuestionRules {
    private QuestionRules() { }

    static void check(List<ExamDocument.Question> questions) {
        Set<String> ids = new HashSet<>();
        for (ExamDocument.Question question : questions) {
            if (!ids.add(question.id())) {
                throw new InvalidRequest("question ids must be unique: " + question.id());
            }
            if (question.isMultipleChoice()) checkOptions(question);
        }
    }

    private static void checkOptions(ExamDocument.Question question) {
        if (new HashSet<>(question.options()).size() < 2) {
            throw new InvalidRequest("a multiple choice question needs at least two different options");
        }
        if (!question.options().contains(question.correctOption())) {
            throw new InvalidRequest("correct_option must be one of the options of question " + question.id());
        }
    }
}
