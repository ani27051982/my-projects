// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.commerce.PlatformTest;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import org.springframework.transaction.support.TransactionTemplate;

/** Replacing a document across the database and the search index, with failures at every step. */
class KnowledgeTest extends PlatformTest {
    private static final RequestPostProcessor EDITOR = as("editor-1", "t-know", "KNOWLEDGE_EDITOR");
    @Autowired private KnowledgeDocumentRepository documents;
    @Autowired private KnowledgeSaga saga;
    @Autowired private MeterRegistry meters;
    @Autowired private TransactionTemplate transaction;

    @BeforeEach
    void index() {
        documents.deleteAll();
        AGENT.put("documents", body -> Map.of("status", "indexed", "chunk_id", "chunk-" + body.get("version").asInt()));
        AGENT.put("activate", body -> Map.of("status", "active"));
        AGENT.put("remove", body -> Map.of("status", "removed"));
        clock.forward(Duration.ofMinutes(5)); // breakers from an earlier test have closed again
    }

    private static Map<String, Object> text(String source, String text) {
        return Map.of("sourceId", source, "title", "Carrier policy", "category", "carrier_policy", "text", text);
    }

    private void upload(String source, String text) throws Exception {
        post("/api/v1/knowledge/documents", text(source, text), EDITOR).andExpect(status().isAccepted())
                .andExpect(jsonPath("$.status").value("PENDING")).andExpect(jsonPath("$.uploadedBy").value("editor-1"));
    }

    private List<String> states() {
        return documents.findAllByTenantIdOrderByUploadedAtDesc("t-know").stream()
                .map(item -> item.getVersion() + ":" + item.getStatus()).toList();
    }

    @Test
    void aNewVersionIsIndexedSwitchedOnAndThenReplacesTheOldOne() throws Exception {
        upload("carrier", "Old text");
        upload("carrier", "New text");
        assertThat(meters.get("commerce.knowledge.oldest.unfinished.seconds").gauge().value()).isGreaterThanOrEqualTo(0);
        assertThat(saga.runDue()).as("the second version waits for the first").isEqualTo(1);
        assertThat(states()).containsExactly("2:PENDING", "1:ACTIVE");
        assertThat(saga.runDue()).isEqualTo(1);
        assertThat(saga.runDue()).isZero();
        assertThat(states()).containsExactly("2:ACTIVE", "1:REPLACED");
        assertThat(meters.get("commerce.knowledge.oldest.unfinished.seconds").gauge().value()).isZero();
        assertThat(AGENT_CALLS).extracting(call -> call.split(" ")[0])
                .containsExactly("documents", "activate", "documents", "activate");
        get("/api/v1/knowledge/documents", analyst("t-know")).andExpect(jsonPath("$[0].chunkId").value("chunk-2"))
                .andExpect(jsonPath("$[0].problem").isEmpty()).andExpect(jsonPath("$.length()").value(2));
        get("/api/v1/knowledge/documents", analyst("t-none")).andExpect(jsonPath("$.length()").value(0));
    }

    /** A claim lasts three minutes, which covers the calls for one document and not for ten. */
    @Test
    void onlyTheDocumentInWorkIsClaimed() throws Exception {
        upload("one", "Text");
        upload("two", "Text");
        List<Integer> free = new java.util.ArrayList<>();
        AGENT.put("activate", body -> {
            free.add(transaction.execute(tx -> documents.lockDue(clock.instant(), 10)).size());
            return Map.of("status", "active");
        });
        while (saga.runDue() > 0) { }
        assertThat(free).as("another replica could take the second one").containsExactly(1, 0);
        assertThat(states()).containsExactlyInAnyOrder("1:ACTIVE", "1:ACTIVE");
    }

    @Test
    void aSearchIndexThatIsAwayIsTriedAgainAndTheOldTextStays() throws Exception {
        upload("retry", "Old text");
        saga.runDue();
        upload("retry", "New text");
        AGENT.put("activate", body -> 503);
        saga.runDue();
        assertThat(states()).containsExactly("2:INDEXED", "1:ACTIVE");
        assertThat(saga.runDue()).as("not due yet").isZero();
        KnowledgeDocument waiting = documents.findAllByTenantIdOrderByUploadedAtDesc("t-know").get(0);
        assertThat(waiting.getAttempts()).isEqualTo(1);
        assertThat(waiting.getNextAttemptAt()).isAfter(clock.instant());
        clock.forward(Duration.ofMinutes(1));
        AGENT.put("activate", body -> Map.of("status", "active"));
        AGENT_CALLS.clear();
        saga.runDue();
        assertThat(states()).containsExactly("2:ACTIVE", "1:REPLACED");
        assertThat(AGENT_CALLS).as("the text is not indexed twice").hasSize(1);
    }

    @Test
    void afterTheLastTryTheNewTextIsTakenOutAgain() throws Exception {
        upload("fails", "Old text");
        saga.runDue();
        upload("fails", "New text");
        AGENT.put("documents", body -> Map.of("chunk_id", " ")); // answers, but without a chunk id
        for (int i = 0; i < KnowledgeSaga.TRIES; i++) {
            saga.runDue();
            clock.forward(Duration.ofMinutes(10));
            AGENT.put("documents", body -> Map.of("chunk_id", 7));
        }
        assertThat(states()).containsExactly("2:FAILED", "1:ACTIVE");
        assertThat(AGENT_CALLS.get(AGENT_CALLS.size() - 1)).startsWith("remove ").contains("\"version\":2");
        assertThat(documents.findAllByTenantIdOrderByUploadedAtDesc("t-know").get(0).getLastError())
                .isEqualTo("The search index could not be reached");
    }

    @Test
    void aRefusedTextFailsAtOnceEvenWhenItCannotBeRemoved() throws Exception {
        AGENT.put("documents", body -> 422);
        AGENT.put("remove", body -> 503);
        upload("refused", "Bad text");
        saga.runDue();
        assertThat(states()).containsExactly("1:FAILED");
        AGENT.put("remove", body -> 422);
        upload("refused", "Bad again");
        saga.runDue();
        assertThat(states()).containsExactly("2:FAILED", "1:FAILED");
    }

    @Test
    void uploadsAreCheckedAndLimitedToEditors() throws Exception {
        post("/api/v1/knowledge/documents", text("x", "t"), analyst("t-know")).andExpect(status().isForbidden());
        post("/api/v1/knowledge/documents", text("bad id", "t"), EDITOR).andExpect(status().isBadRequest());
        KnowledgeDocumentRepository busy = mock(KnowledgeDocumentRepository.class);
        when(busy.saveAndFlush(any())).thenThrow(new DataIntegrityViolationException("unique"));
        Jwt jwt = Jwt.withTokenValue("t").header("alg", "none").subject("e").claim("tenant_id", "t").build();
        assertThatThrownBy(() -> new KnowledgeController(busy, clock).upload(
                new KnowledgeController.UploadRequest("s", "t", "carrier_policy", "x"), jwt))
                .isInstanceOf(KnowledgeController.VersionConflictException.class);
    }
}
