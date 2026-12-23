// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import com.animesh.commerce.agent.AgentRequestRejectedException;
import com.animesh.commerce.agent.AgentUnavailableException;
import com.animesh.commerce.agent.KnowledgeClient;
import com.animesh.commerce.knowledge.KnowledgeDocument.Status;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Brings a new version of a document into the search index and the database, which can't share a
 * transaction. The steps are: index the text without using it, switch searches over to it, and only then
 * drop the old text. Each step may be repeated, so a restart carries on from the saved status. After the
 * last try the new text is taken out again and the old version stays in use.
 */
@Component
public class KnowledgeSaga {
    private static final Logger LOG = LoggerFactory.getLogger(KnowledgeSaga.class);
    /** With the doubling waits between them, about ten minutes. */
    static final int TRIES = 8;
    private static final int BATCH = 10;
    /** Longer than three calls to the index can take. */
    private static final Duration CLAIM = Duration.ofMinutes(3);
    private final KnowledgeDocumentRepository documents;
    private final KnowledgeClient index;
    private final TransactionTemplate transaction;
    private final Clock clock;
    private final Duration firstWait;

    public KnowledgeSaga(KnowledgeDocumentRepository documents, KnowledgeClient index, TransactionTemplate transaction,
                         Clock clock, @Value("${commerce.knowledge.first-wait:PT5S}") Duration firstWait,
                         MeterRegistry meters) {
        this.documents = documents;
        this.index = index;
        this.transaction = transaction;
        this.clock = clock;
        this.firstWait = firstWait;
        Gauge.builder("commerce.knowledge.oldest.unfinished.seconds", this, KnowledgeSaga::oldestSeconds)
                .description("Age of the oldest document that is not in use yet").register(meters);
    }

    /** Works on every document that is due and returns how many there were. */
    public int runDue() {
        List<KnowledgeDocument> due = transaction.execute(tx -> claim());
        due.forEach(this::run);
        return due.size();
    }

    private List<KnowledgeDocument> claim() {
        Instant now = clock.instant();
        List<String> ids = documents.lockDue(now, BATCH);
        if (ids.isEmpty()) return List.of();
        documents.claim(ids, now.plus(CLAIM));
        return documents.findAllById(ids);
    }

    private void run(KnowledgeDocument document) {
        String tenant = document.getTenantId();
        String source = document.getSourceId();
        try {
            if (document.getStatus() == Status.PENDING) {
                document.indexed(index.index(Map.of("tenant_id", tenant, "source_id", source,
                        "version", document.getVersion(), "title", document.getTitle(),
                        "category", document.getCategory(), "text", document.getBody())));
                save(document);
            }
            index.activate(tenant, source, document.getVersion());
            document.activated();
            transaction.executeWithoutResult(tx -> {
                documents.save(document);
                documents.replaceBefore(tenant, source, document.getVersion());
            });
        } catch (AgentRequestRejectedException refused) {
            undo(document, "The text was refused");
        } catch (AgentUnavailableException away) {
            if (document.getAttempts() + 1 >= TRIES) {
                undo(document, "The search index could not be reached");
                return;
            }
            document.failedTry("The search index could not be reached", clock.instant(), firstWait);
            save(document);
        }
    }

    /** Leaves the older version in use. Index points that can't be removed now are harmless: no search uses them. */
    private void undo(KnowledgeDocument document, String why) {
        try {
            index.remove(document.getTenantId(), document.getSourceId(), document.getVersion());
        } catch (AgentUnavailableException | AgentRequestRejectedException error) {
            LOG.warn("Version {} of a document failed and its unused text is still in the index", document.getVersion());
        }
        document.failed(why);
        save(document);
    }

    private void save(KnowledgeDocument document) {
        transaction.executeWithoutResult(tx -> documents.save(document));
    }

    private double oldestSeconds() {
        return documents.oldestUnfinished()
                .map(since -> Duration.between(since, clock.instant()).toMillis() / 1000.0).orElse(0.0);
    }
}
