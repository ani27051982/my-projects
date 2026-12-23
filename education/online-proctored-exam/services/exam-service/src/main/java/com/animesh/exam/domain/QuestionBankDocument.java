// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import java.time.Instant;
import java.util.List;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

/** Questions kept for many exams. A published exam has its own copy, so a later change never reaches it. */
@Document("question_banks")
@CompoundIndex(name = "banks_by_tenant", def = "{'tenant_id': 1, 'name': 1}")
public class QuestionBankDocument {
    @Id private String id;
    @Field("tenant_id") private String tenantId;
    private String name;
    private String description;
    private List<ExamDocument.Question> questions;
    private int version;
    @Field("updated_at") private Instant updatedAt;

    protected QuestionBankDocument() { }

    public QuestionBankDocument(String id, String tenantId, String name, String description,
            List<ExamDocument.Question> questions, Instant now) {
        this.id = id;
        this.tenantId = tenantId;
        this.name = name;
        this.description = description;
        this.questions = List.copyOf(questions);
        this.version = 1;
        this.updatedAt = now;
    }

    public String getId() { return id; }
    public String getName() { return name; }
    public String getDescription() { return description; }
    public List<ExamDocument.Question> getQuestions() { return List.copyOf(questions); }
    public int getVersion() { return version; }
    public Instant getUpdatedAt() { return updatedAt; }
}
