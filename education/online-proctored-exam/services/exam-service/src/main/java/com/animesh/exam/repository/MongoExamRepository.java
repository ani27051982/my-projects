// Author: Animesh Kumar Dubey
package com.animesh.exam.repository;

import com.animesh.exam.domain.ExamDocument;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.FindAndModifyOptions;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Repository;

@Repository
public class MongoExamRepository implements ExamRepository {
    private static final int LIST_LIMIT = 200;
    private final MongoTemplate mongo;

    public MongoExamRepository(MongoTemplate mongo) { this.mongo = mongo; }

    @Override
    public ExamDocument insert(ExamDocument exam) { return mongo.insert(exam); }

    @Override
    public Optional<ExamDocument> findByIdAndTenant(String id, String tenantId) {
        return Optional.ofNullable(mongo.findOne(Query.query(byId(id, tenantId)), ExamDocument.class));
    }

    @Override
    public Optional<ExamDocument> findPublishedByIdAndTenant(String id, String tenantId) {
        Query query = Query.query(byId(id, tenantId).and("status").is("PUBLISHED"));
        return Optional.ofNullable(mongo.findOne(query, ExamDocument.class));
    }

    @Override
    public List<ExamDocument> findByTenant(String tenantId, boolean publishedOnly) {
        Criteria criteria = Criteria.where("tenantId").is(tenantId);
        if (publishedOnly) criteria = criteria.and("status").is("PUBLISHED");
        return mongo.find(Query.query(criteria).with(Sort.by(Sort.Direction.DESC, "createdAt")).limit(LIST_LIMIT),
                ExamDocument.class);
    }

    @Override
    public Optional<ExamDocument> publish(String id, String tenantId, List<ExamDocument.Question> questions, Instant now) {
        Query query = Query.query(byId(id, tenantId).and("status").is("DRAFT"));
        Update update = new Update().set("status", "PUBLISHED").set("questions", questions).set("publishedAt", now);
        return Optional.ofNullable(mongo.findAndModify(query, update,
                FindAndModifyOptions.options().returnNew(true), ExamDocument.class));
    }

    private static Criteria byId(String id, String tenantId) {
        return Criteria.where("id").is(id).and("tenantId").is(tenantId);
    }
}
