// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.proctoring.ProctorSignal;
import java.util.List;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

/** Extra time and switched-off signals for one student in one exam. The reason is never stored. */
@Document("accommodations")
@CompoundIndex(name = "tenant_exam", def = "{'tenant_id': 1, 'exam_id': 1}")
public class AccommodationDocument {
    @Id private String id;
    @Field("tenant_id") private String tenantId;
    @Field("exam_id") private String examId;
    @Field("student_id") private String studentId;
    @Field("extra_time_percent") private int extraTimePercent;
    @Field("disabled_signals") private List<ProctorSignal> disabledSignals = List.of();

    protected AccommodationDocument() { }

    public AccommodationDocument(String tenantId, String examId, String studentId, int extraTimePercent,
            List<ProctorSignal> disabledSignals) {
        this.id = idFor(tenantId, examId, studentId);
        this.tenantId = tenantId;
        this.examId = examId;
        this.studentId = studentId;
        this.extraTimePercent = extraTimePercent;
        this.disabledSignals = List.copyOf(disabledSignals);
    }

    /** One per student and exam: saving again replaces it. */
    public static String idFor(String tenantId, String examId, String studentId) {
        return tenantId + "/" + examId + "/" + studentId;
    }

    public String getStudentId() { return studentId; }
    public int getExtraTimePercent() { return extraTimePercent; }
    public List<ProctorSignal> getDisabledSignals() { return List.copyOf(disabledSignals); }
}
