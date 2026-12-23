// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.AttemptDocument.PaperItem;
import com.animesh.exam.domain.ExamDocument.Draw;
import com.animesh.exam.domain.ExamDocument.Question;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.random.RandomGenerator;

/**
 * Draws one student's paper: every fixed question, some from each bank, and the order of questions and
 * options where the exam asks for it. The paper is stored with the attempt, so a refresh shows the same.
 */
final class PaperMaker {
    private PaperMaker() { }

    static List<PaperItem> draw(ExamDocument exam, RandomGenerator random) {
        List<Question> chosen = new ArrayList<>(exam.getQuestions().stream().filter(q -> q.bankId() == null).toList());
        for (Draw draw : exam.getDraws()) {
            List<Question> bank = new ArrayList<>(exam.getQuestions().stream()
                    .filter(question -> draw.bankId().equals(question.bankId())).toList());
            Collections.shuffle(bank, random);
            chosen.addAll(bank.subList(0, draw.count()));
        }
        if (exam.isShuffleQuestions()) Collections.shuffle(chosen, random);
        return chosen.stream().map(question -> new PaperItem(question.id(), options(exam, question, random))).toList();
    }

    private static List<String> options(ExamDocument exam, Question question, RandomGenerator random) {
        List<String> options = new ArrayList<>(question.options());
        if (exam.isShuffleOptions()) Collections.shuffle(options, random);
        return options;
    }
}
