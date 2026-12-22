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
    private List<Question> questions;
    private String status;
    private int version;
    @Field("created_at") private Instant createdAt;
    @Field("published_at") private Instant publishedAt;

    protected ExamDocument() { }

    public ExamDocument(String id, String tenantId, String title, String description, int durationMinutes,
            int maxAttempts, boolean proctored, List<Question> questions, Instant createdAt) {
        this.id = id;
        this.tenantId = tenantId;
        this.title = title;
        this.description = description;
        this.durationMinutes = durationMinutes;
        this.maxAttempts = maxAttempts;
        this.proctored = proctored;
        this.questions = List.copyOf(questions);
        this.status = "DRAFT";
        this.version = 1;
        this.createdAt = createdAt;
    }

    public Optional<Question> findQuestion(String questionId) {
        return questions.stream().filter(question -> question.id().equals(questionId)).findFirst();
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getTitle() { return title; }
    public String getDescription() { return description; }
    public int getDurationMinutes() { return durationMinutes; }
    public int getMaxAttempts() { return Math.max(1, maxAttempts); }
    public boolean isProctored() { return proctored; }
    public List<Question> getQuestions() { return List.copyOf(questions); }
    public String getStatus() { return status; }
    public int getVersion() { return version; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getPublishedAt() { return publishedAt; }

    /**
     * The explicit field name matters: Spring Data maps a nested property called "id" to "_id",
     * so questions written by a script under "id" would otherwise come back without one.
     */
    public record Question(@Field("question_id") String id, String prompt, String type,
            List<String> options, int points, @Field("correct_option") String correctOption) {
        public Question { options = options == null ? List.of() : List.copyOf(options); }

        public boolean isMultipleChoice() { return "multiple_choice".equals(type); }

        /** What a student may see: the same question without its solution. */
        public Question withoutSolution() { return new Question(id, prompt, type, options, points, null); }
    }
}
