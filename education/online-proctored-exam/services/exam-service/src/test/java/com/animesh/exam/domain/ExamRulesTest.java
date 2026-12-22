// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ExamDocument.Question;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.repository.ExamRepository;
import com.animesh.exam.support.TransactionRetry;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ExamRulesTest {
    private static final Instant NOW = Instant.parse("2026-12-01T10:00:00Z");
    private static final Question CHOICE = new Question("mc", "Pick", "multiple_choice", List.of("A", "B"), 2, "B");
    private static final Question TEXT = new Question("text", "Explain", "short_text", null, 5, null);
    private static final ExamDocument EXAM = new ExamDocument("e", "t", "title", "", 60, 1, false, List.of(CHOICE, TEXT), NOW);

    @Test
    void checksQuestionsBeforeAnExamIsStored() {
        assertRefused(List.of(), "at least one question");
        assertRefused(null, "at least one question");
        assertRefused(List.of(TEXT, TEXT), "unique");
        assertRefused(List.of(new Question("q", "?", "multiple_choice", List.of("A", "A"), 1, "A")), "two different options");
        assertRefused(List.of(new Question("q", "?", "multiple_choice", List.of("A", "B"), 1, "C")), "one of the options");
    }

    @Test
    void checksAnswers() {
        String longest = "x".repeat(AnswerValidator.MAX_TEXT_LENGTH);
        AnswerValidator.validate(EXAM, "mc", "A");
        AnswerValidator.validate(EXAM, "text", longest);
        assertThatThrownBy(() -> AnswerValidator.validate(EXAM, "text", longest + "x")).isInstanceOf(InvalidRequest.class);
        assertThatThrownBy(() -> AnswerValidator.validate(EXAM, "text", Map.of("$set", 1))).isInstanceOf(InvalidRequest.class);
        assertThatThrownBy(() -> AnswerValidator.validate(EXAM, "other", "A")).isInstanceOf(InvalidRequest.class);
    }

    @Test
    void marksChoicesAndEmptyAnswersAndLeavesTextToAPerson() {
        MarkingService marking = new MarkingService(null, null, Clock.systemUTC());
        Map<String, Mark> right = marking.automaticMarks(EXAM, Map.of("mc", "B", "text", "words"), NOW);
        assertThat(right).containsOnlyKeys("mc");
        assertThat(right.get("mc").points()).isEqualTo(2);
        assertThat(marking.automaticMarks(EXAM, Map.of("mc", "A", "text", " "), NOW).values()).extracting(Mark::points).containsExactly(0, 0);
    }

    @Test
    void extraTimeMovesTheDeadline() {
        AttemptDocument attempt = attempt("a", 25);
        assertThat(attempt.getExpiresAt()).isEqualTo(NOW.plus(Duration.ofMinutes(75)));
        assertThat(attempt.isOpenAt(attempt.getExpiresAt())).isFalse();
    }

    @Test
    void oneAttemptThatCantBeClosedDoesNotHoldUpTheRest() {
        AttemptService attempts = mock(AttemptService.class);
        AttemptDocument broken = attempt("broken", 0);
        AttemptDocument fine = attempt("fine", 0);
        when(attempts.findExpired(AttemptExpiryJob.BATCH_SIZE)).thenReturn(List.of(broken, fine));
        when(attempts.closeExpired("broken", "t")).thenThrow(new IllegalStateException());
        new AttemptExpiryJob(attempts, new TransactionRetry()).closeExpiredAttempts();
        verify(attempts).closeExpired("fine", "t");
    }

    private static AttemptDocument attempt(String id, int extraTimePercent) {
        return new AttemptDocument(id, EXAM, "s", "key", 1, extraTimePercent, NOW);
    }

    private static void assertRefused(List<Question> questions, String message) {
        ExamService service = new ExamService(mock(ExamRepository.class), mock(OutboxService.class), Clock.systemUTC());
        assertThatThrownBy(() -> service.create("t", "title", "", 60, 1, false, questions))
                .isInstanceOf(InvalidRequest.class).hasMessageContaining(message);
    }
}
