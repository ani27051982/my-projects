// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import java.time.Clock;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.FindAndModifyOptions;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Service;

@Service
public class QuestionBankService {
    private static final int LIST_LIMIT = 200;
    private final MongoTemplate mongo;
    private final Clock clock;

    public QuestionBankService(MongoTemplate mongo, Clock clock) {
        this.mongo = mongo;
        this.clock = clock;
    }

    public QuestionBankDocument create(String tenantId, String name, String description, List<ExamDocument.Question> questions) {
        QuestionRules.check(questions);
        return mongo.insert(new QuestionBankDocument(UUID.randomUUID().toString(), tenantId, name, description,
                questions, clock.instant()));
    }

    /** Replaces the content, if nobody else changed the bank since this version was read. */
    public QuestionBankDocument replace(String bankId, String tenantId, int version, String name, String description,
            List<ExamDocument.Question> questions) {
        QuestionRules.check(questions);
        get(bankId, tenantId);
        Query unchanged = Query.query(byId(bankId, tenantId).and("version").is(version));
        Update update = new Update().set("name", name).set("description", description).set("questions", questions)
                .set("updatedAt", clock.instant()).inc("version", 1);
        return Optional.ofNullable(mongo.findAndModify(unchanged, update,
                        FindAndModifyOptions.options().returnNew(true), QuestionBankDocument.class))
                .orElseThrow(() -> new Conflict("someone else changed this question bank; load it again"));
    }

    public void delete(String bankId, String tenantId) {
        get(bankId, tenantId);
        mongo.remove(Query.query(byId(bankId, tenantId)), QuestionBankDocument.class);
    }

    public QuestionBankDocument get(String bankId, String tenantId) {
        return Optional.ofNullable(mongo.findOne(Query.query(byId(bankId, tenantId)), QuestionBankDocument.class))
                .orElseThrow(() -> new NotFound("question bank"));
    }

    public List<QuestionBankDocument> list(String tenantId) {
        return mongo.find(Query.query(Criteria.where("tenantId").is(tenantId)).with(Sort.by("name")).limit(LIST_LIMIT),
                QuestionBankDocument.class);
    }

    /**
     * Copies of the questions that these draws can choose from. All questions of a bank must be worth the
     * same, because every student's paper has to have the same number of points.
     */
    List<ExamDocument.Question> copyFor(List<ExamDocument.Draw> draws, String tenantId) {
        List<ExamDocument.Question> copies = new ArrayList<>();
        for (ExamDocument.Draw draw : draws) {
            QuestionBankDocument bank = get(draw.bankId(), tenantId);
            List<ExamDocument.Question> questions = bank.getQuestions();
            if (questions.size() < draw.count()) {
                throw new InvalidRequest("question bank " + bank.getName() + " has only " + questions.size() + " questions");
            }
            if (questions.stream().mapToInt(ExamDocument.Question::points).distinct().count() > 1) {
                throw new InvalidRequest("all questions of question bank " + bank.getName() + " must be worth the same points");
            }
            questions.forEach(question -> copies.add(question.fromBank(bank.getId())));
        }
        return copies;
    }

    private static Criteria byId(String bankId, String tenantId) {
        return Criteria.where("id").is(bankId).and("tenantId").is(tenantId);
    }
}
