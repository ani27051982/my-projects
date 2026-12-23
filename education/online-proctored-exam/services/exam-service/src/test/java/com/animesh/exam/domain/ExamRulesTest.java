// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.AdditionalAnswers.returnsFirstArg;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ExamDocument.Draw;
import com.animesh.exam.domain.ExamDocument.Question;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.repository.AttemptRepository;
import com.animesh.exam.repository.ExamRepository;
import com.animesh.exam.support.TransactionRetry;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Random;
import java.util.Set;
import java.util.stream.IntStream;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;

class ExamRulesTest {
    private static final Instant NOW = Instant.parse("2026-12-01T10:00:00Z");
    private static final Question CHOICE = new Question("mc", "Pick", "multiple_choice", List.of("A", "B"), 2, "B", null);
    private static final Question TEXT = new Question("text", "Explain", "short_text", null, 5, null, null);
    private static final ExamDocument EXAM = new ExamDocument("e", "t",
            draft(List.of(CHOICE, TEXT), List.of(), null, null), NOW);

    private final AttemptRepository attemptData = mock(AttemptRepository.class);
    private final ExamRepository examData = mock(ExamRepository.class);

    @Test
    void checksQuestionsBeforeAnExamIsStored() {
        assertRefused(List.of(), "at least one question");
        assertRefused(draft(null, null, null, null), "at least one question");
        assertRefused(List.of(TEXT, TEXT), "unique");
        assertRefused(List.of(new Question("q", "?", "multiple_choice", List.of("A", "A"), 1, "A", null)), "two different options");
        assertRefused(List.of(new Question("q", "?", "multiple_choice", List.of("A", "B"), 1, "C", null)), "one of the options");
        assertRefused(draft(List.of(TEXT), List.of(new Draw("b", 1), new Draw("b", 2)), null, null), "only once");
        assertRefused(draft(List.of(TEXT), List.of(), NOW, NOW), "later than opens_at");
        ExamService accepting = new ExamService(mock(ExamRepository.class, returnsFirstArg()), mock(QuestionBankService.class),
                mock(OutboxService.class), Clock.systemUTC());
        assertThat(accepting.create("t", draft(List.of(TEXT), List.of(), NOW, null)).getOpensAt()).isEqualTo(NOW);
        assertThat(accepting.create("t", draft(List.of(TEXT), List.of(), null, NOW)).getClosesAt()).isEqualTo(NOW);
    }

    @Test
    void checksAnswers() {
        String longest = "x".repeat(AnswerValidator.MAX_TEXT_LENGTH);
        AnswerValidator.validate(EXAM.getQuestions(), "mc", "A");
        AnswerValidator.validate(EXAM.getQuestions(), "text", longest);
        assertThatThrownBy(() -> AnswerValidator.validate(EXAM.getQuestions(), "text", longest + "x")).isInstanceOf(InvalidRequest.class);
        assertThatThrownBy(() -> AnswerValidator.validate(EXAM.getQuestions(), "text", Map.of("$set", 1))).isInstanceOf(InvalidRequest.class);
        assertThatThrownBy(() -> AnswerValidator.validate(EXAM.getQuestions(), "other", "A")).isInstanceOf(InvalidRequest.class);
    }

    @Test
    void marksChoicesAndEmptyAnswersAndLeavesTextToAPerson() {
        MarkingService marking = new MarkingService(null, null, Clock.systemUTC());
        Map<String, Mark> right = marking.automaticMarks(EXAM.getQuestions(), Map.of("mc", "B", "text", "words"), NOW);
        assertThat(right).containsOnlyKeys("mc");
        assertThat(right.get("mc").points()).isEqualTo(2);
        assertThat(marking.automaticMarks(EXAM.getQuestions(), Map.of("mc", "A", "text", " "), NOW).values()).extracting(Mark::points).containsExactly(0, 0);
    }

    @Test
    void extraTimeMovesTheDeadline() {
        AttemptDocument attempt = attempt("a", 25);
        assertThat(attempt.getExpiresAt()).isEqualTo(NOW.plus(Duration.ofMinutes(75)));
        assertThat(attempt.isOpenAt(attempt.getExpiresAt())).isFalse();
    }

    @Test
    void whoLosesARaceHearsAboutItAndNothingIsOverwritten() {
        when(attemptData.findById("a", "t")).thenReturn(Optional.of(attempt("a", 0)));
        when(examData.findPublishedByIdAndTenant("e", "t")).thenReturn(Optional.of(EXAM));
        when(examData.findByIdAndTenant("e", "t")).thenReturn(Optional.of(EXAM));
        assertThatThrownBy(() -> attempts(NOW).saveAnswer("a", "t", "s", "mc", "A", 1)).isInstanceOf(Conflict.class);
        assertThatThrownBy(() -> attempts(NOW).submit("a", "t", "s")).isInstanceOf(Conflict.class);
        ExamService exams = new ExamService(examData, mock(QuestionBankService.class), mock(OutboxService.class), Clock.systemUTC());
        assertThatThrownBy(() -> exams.publish("e", "t")).isInstanceOf(Conflict.class);
    }

    @Test
    void submittingAfterTheEndSaysThatTheTimeWasOver() {
        when(attemptData.findById("a", "t")).thenReturn(Optional.of(attempt("a", 0)));
        when(examData.findByIdAndTenant("e", "t")).thenReturn(Optional.of(EXAM));
        Instant late = NOW.plus(Duration.ofMinutes(60));
        assertThatThrownBy(() -> attempts(late).submit("a", "t", "s")).isInstanceOf(Conflict.class);
        verify(attemptData).submitIfInProgress(eq("a"), eq("t"), eq(SubmitReason.TIME_EXPIRED), any(), any());
    }

    @Test
    void theSameKeyGivesTheSameAttemptEvenAfterItsEnd() {
        AttemptDocument first = attempt("a", 0);
        when(attemptData.findByExamAndStudent("e", "t", "s")).thenReturn(List.of(first));
        assertThat(attempts(NOW.plus(Duration.ofDays(1))).start("e", "t", "s", "key")).isSameAs(first);
    }

    private AttemptService attempts(Instant now) {
        return new AttemptService(attemptData, examData, mock(AccommodationService.class), mock(MarkingService.class),
                mock(OutboxService.class), Clock.fixed(now, ZoneOffset.UTC), Duration.ofSeconds(5));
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
        return new AttemptDocument(id, EXAM, "s", "key", 1, extraTimePercent, List.of(), NOW);
    }

    @Test
    void papersDifferButHaveTheSameLengthAndPoints() {
        List<Question> pool = IntStream.range(0, 12).mapToObj(n -> new Question("p" + n, "?", "multiple_choice",
                List.of("1", "2", "3", "4"), 3, "1", null).fromBank("bank")).toList();
        ExamDraft draft = new ExamDraft("title", "", 60, 1, false, Stream.concat(Stream.of(CHOICE, TEXT), pool.stream()).toList(),
                List.of(new Draw("bank", 4)), true, true, null, null);
        ExamDocument exam = new ExamDocument("e", "t", draft, NOW);
        assertThat(exam.paperLength()).isEqualTo(6);
        Random random = new Random(7);
        Set<List<String>> orders = new HashSet<>();
        Set<List<String>> options = new HashSet<>();
        for (int student = 0; student < 40; student++) {
            List<Question> paper = exam.questionsOf(PaperMaker.draw(exam, random));
            assertThat(paper).extracting(Question::id).hasSize(6).doesNotHaveDuplicates().contains("mc", "text");
            assertThat(paper.stream().mapToInt(Question::points).sum()).isEqualTo(2 + 5 + 4 * 3);
            orders.add(paper.stream().map(Question::id).toList());
            paper.stream().filter(question -> "bank".equals(question.bankId())).forEach(question -> {
                assertThat(question.options()).containsExactlyInAnyOrder("1", "2", "3", "4");
                options.add(question.options());
            });
        }
        assertThat(orders).hasSizeGreaterThan(30);
        assertThat(options).hasSizeGreaterThan(10);
    }

    @Test
    void withoutShufflingEveryPaperHasTheOrderOfTheExam() {
        assertThat(EXAM.questionsOf(PaperMaker.draw(EXAM, new Random(1)))).isEqualTo(List.of(CHOICE, TEXT));
        assertThat(EXAM.questionsOf(List.of())).as("attempts from before papers existed").isEqualTo(List.of(CHOICE, TEXT));
    }

    private static ExamDraft draft(List<Question> questions, List<Draw> draws, Instant opens, Instant closes) {
        return new ExamDraft("title", "", 60, 1, false, questions, draws, false, false, opens, closes);
    }

    private static void assertRefused(List<Question> questions, String message) {
        assertRefused(draft(questions, null, null, null), message);
    }

    private static void assertRefused(ExamDraft draft, String message) {
        ExamService service = new ExamService(mock(ExamRepository.class), mock(QuestionBankService.class),
                mock(OutboxService.class), Clock.systemUTC());
        assertThatThrownBy(() -> service.create("t", draft))
                .isInstanceOf(InvalidRequest.class).hasMessageContaining(message);
    }
}
