// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

@Document("exams")
@CompoundIndex(name = "tenant_exam_status", def = "{'tenant_id': 1, 'status': 1}")
public class ExamDocument {
    @Id private String id;
    @Field("tenant_id") private String tenantId;
    private String title;
    private String description;
    @Field("duration_minutes") private int durationMinutes;
    @Field("max_attempts") private int maxAttempts;
    private boolean proctored;
    /** The fixed questions and, once published, copies of the banks' questions to draw from. */
    private List<Question> questions;
    private List<Draw> draws;
    @Field("shuffle_questions") private boolean shuffleQuestions;
    @Field("shuffle_options") private boolean shuffleOptions;
    @Field("opens_at") private Instant opensAt;
    @Field("closes_at") private Instant closesAt;
    private String status;
    private int version;
    @Field("created_at") private Instant createdAt;
    @Field("published_at") private Instant publishedAt;

    protected ExamDocument() { }

    public ExamDocument(String id, String tenantId, ExamDraft draft, Instant createdAt) {
        this.id = id;
        this.tenantId = tenantId;
        this.title = draft.title();
        this.description = draft.description();
        this.durationMinutes = draft.durationMinutes();
        this.maxAttempts = draft.maxAttempts();
        this.proctored = draft.proctored();
        this.questions = draft.questions();
        this.draws = draft.draws();
        this.shuffleQuestions = draft.shuffleQuestions();
        this.shuffleOptions = draft.shuffleOptions();
        this.opensAt = draft.opensAt();
        this.closesAt = draft.closesAt();
        this.status = "DRAFT";
        this.version = 1;
        this.createdAt = createdAt;
    }

    public Optional<Question> findQuestion(String questionId) {
        return questions.stream().filter(question -> question.id().equals(questionId)).findFirst();
    }

    /** How many questions every student gets. */
    public int paperLength() {
        return (int) questions.stream().filter(question -> question.bankId() == null).count()
                + getDraws().stream().mapToInt(Draw::count).sum();
    }

    /** The questions of one paper in its own order. Attempts from before papers existed have all of them. */
    public List<Question> questionsOf(List<AttemptDocument.PaperItem> paper) {
        if (paper.isEmpty()) return getQuestions();
        return paper.stream().map(item -> findQuestion(item.questionId()).orElseThrow().withOptions(item.options())).toList();
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getTitle() { return title; }
    public String getDescription() { return description; }
    public int getDurationMinutes() { return durationMinutes; }
    public int getMaxAttempts() { return Math.max(1, maxAttempts); }
    public boolean isProctored() { return proctored; }
    public List<Question> getQuestions() { return List.copyOf(questions); }
    public List<Draw> getDraws() { return draws == null ? List.of() : List.copyOf(draws); }
    public boolean isShuffleQuestions() { return shuffleQuestions; }
    public boolean isShuffleOptions() { return shuffleOptions; }
    public Instant getOpensAt() { return opensAt; }
    public Instant getClosesAt() { return closesAt; }
    public String getStatus() { return status; }
    public int getVersion() { return version; }
    public Instant getPublishedAt() { return publishedAt; }

    /** Every student gets this many questions of this bank, chosen at random. */
    public record Draw(@Field("bank_id") String bankId, int count) { }

    /**
     * The explicit field name matters: Spring Data maps a nested property called "id" to "_id",
     * so questions written by a script under "id" would otherwise come back without one.
     */
    public record Question(@Field("question_id") String id, String prompt, String type,
            List<String> options, int points, @Field("correct_option") String correctOption,
            @Field("bank_id") String bankId) {
        public Question { options = options == null ? List.of() : List.copyOf(options); }

        /** A copy for an exam. The bank's id in front keeps the ids of two banks apart. */
        Question fromBank(String bank) {
            return new Question(bank + "_" + id, prompt, type, options, points, correctOption, bank);
        }

        Question withOptions(List<String> ordered) {
            return new Question(id, prompt, type, ordered, points, correctOption, bankId);
        }

        public boolean isMultipleChoice() { return "multiple_choice".equals(type); }

        /** What a student may see: the same question without its solution. */
        public Question withoutSolution() { return new Question(id, prompt, type, options, points, null, null); }
    }
}
