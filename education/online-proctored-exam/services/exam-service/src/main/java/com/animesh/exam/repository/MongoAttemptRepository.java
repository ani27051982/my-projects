// Author: Animesh Kumar Dubey
package com.animesh.exam.repository;

import com.animesh.exam.domain.AttemptDocument;
import com.animesh.exam.domain.AttemptStatus;
import com.animesh.exam.domain.Mark;
import com.animesh.exam.domain.SubmitReason;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.FindAndModifyOptions;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Repository;

@Repository
public class MongoAttemptRepository implements AttemptRepository {
    private final MongoTemplate mongo;

    public MongoAttemptRepository(MongoTemplate mongo) { this.mongo = mongo; }

    @Override
    public Optional<AttemptDocument> findById(String id, String tenantId) {
        Query query = Query.query(Criteria.where("id").is(id).and("tenantId").is(tenantId));
        return Optional.ofNullable(mongo.findOne(query, AttemptDocument.class));
    }

    @Override
    public List<AttemptDocument> findByExamAndStudent(String examId, String tenantId, String studentId) {
        Query query = Query.query(Criteria.where("tenantId").is(tenantId).and("examId").is(examId)
                .and("studentId").is(studentId)).with(Sort.by(Sort.Direction.ASC, "attemptNumber"));
        return mongo.find(query, AttemptDocument.class);
    }

    @Override
    public List<AttemptDocument> findByStudent(String tenantId, String studentId) {
        return newest(Criteria.where("tenantId").is(tenantId).and("studentId").is(studentId));
    }

    @Override
    public List<AttemptDocument> findByExam(String examId, String tenantId, AttemptDocument after) {
        Criteria criteria = Criteria.where("tenantId").is(tenantId).and("examId").is(examId);
        if (after != null) {
            criteria.orOperator(Criteria.where("createdAt").lt(after.getCreatedAt()),
                    Criteria.where("createdAt").is(after.getCreatedAt()).and("id").lt(after.getId()));
        }
        return newest(criteria);
    }

    private List<AttemptDocument> newest(Criteria criteria) {
        return mongo.find(Query.query(criteria).with(Sort.by(Sort.Direction.DESC, "createdAt", "id")).limit(LIST_LIMIT),
                AttemptDocument.class);
    }

    @Override
    public List<AttemptDocument> findOpenWithDeadlineBefore(Instant deadline, int limit) {
        Query query = Query.query(Criteria.where("status").is(AttemptStatus.IN_PROGRESS)
                .and("expiresAt").lt(deadline)).with(Sort.by(Sort.Direction.ASC, "expiresAt")).limit(limit);
        return mongo.find(query, AttemptDocument.class);
    }

    @Override
    public void extendDeadline(String attemptId, String tenantId, Instant expiresAt) {
        Query query = Query.query(Criteria.where("id").is(attemptId).and("tenantId").is(tenantId)
                .and("status").is(AttemptStatus.IN_PROGRESS).and("expiresAt").lt(expiresAt));
        mongo.updateFirst(query, new Update().set("expiresAt", expiresAt), AttemptDocument.class);
    }

    @Override
    public AttemptDocument insert(AttemptDocument attempt) { return mongo.insert(attempt); }

    @Override
    public Optional<AttemptDocument> saveAnswerIfSequenceAdvances(String attemptId, String tenantId, String studentId,
            String questionId, Object answer, long sequence, Instant now) {
        Query query = Query.query(Criteria.where("id").is(attemptId).and("tenantId").is(tenantId)
                .and("studentId").is(studentId).and("status").is(AttemptStatus.IN_PROGRESS)
                .and("sequence").lt(sequence));
        Update update = new Update().set("answers." + questionId, answer)
                .set("sequence", sequence).set("updatedAt", now);
        return findAndModify(query, update);
    }

    @Override
    public Optional<AttemptDocument> submitIfInProgress(String attemptId, String tenantId, SubmitReason reason,
            Map<String, Mark> marks, Instant now) {
        Query query = Query.query(Criteria.where("id").is(attemptId).and("tenantId").is(tenantId)
                .and("status").is(AttemptStatus.IN_PROGRESS));
        Update update = new Update().set("status", AttemptStatus.SUBMITTED).set("submitReason", reason)
                .set("marks", marks).set("submittedAt", now).set("updatedAt", now);
        return findAndModify(query, update);
    }

    @Override
    public Optional<AttemptDocument> saveMark(String attemptId, String tenantId, String questionId, Mark mark) {
        Query query = Query.query(Criteria.where("id").is(attemptId).and("tenantId").is(tenantId)
                .and("status").is(AttemptStatus.SUBMITTED));
        return findAndModify(query, new Update().set("marks." + questionId, mark).set("updatedAt", mark.markedAt()));
    }

    private Optional<AttemptDocument> findAndModify(Query query, Update update) {
        return Optional.ofNullable(mongo.findAndModify(query, update,
                FindAndModifyOptions.options().returnNew(true), AttemptDocument.class));
    }
}
