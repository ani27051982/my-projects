// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.payments.outbox.OutboxEvent;
import com.animesh.payments.outbox.OutboxRepository;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.HeldResolution;
import com.animesh.payments.payout.HeldResolutionRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import com.animesh.payments.payout.RouteDecision;
import com.animesh.payments.payout.RouteDecisionRepository;
import com.animesh.payments.saga.SagaMetrics;
import com.animesh.payments.saga.SagaRunner;
import dev.dbos.transact.DBOS;
import io.micrometer.core.instrument.MeterRegistry;
import java.math.BigDecimal;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import tools.jackson.databind.JsonNode;

/** Partners that go silent, services that stop half way, and operators who sort out the rest. */
@SpringBootTest(properties = {"corridor.partners.status-checks=PT0.2S,PT0.2S,PT0.2S",
        "corridor.saga.answer-within=PT10S", "corridor.saga.stale-after=PT10M"})
class SagaIntegrationTest extends PlatformTest {
    @Autowired
    private PayoutRepository payouts;
    @Autowired
    private AttemptRepository attempts;
    @Autowired
    private RouteDecisionRepository decisions;
    @Autowired
    private HeldResolutionRepository resolutions;
    @Autowired
    private OutboxRepository outbox;
    @Autowired
    private SagaRunner sagas;
    @Autowired
    private SagaMetrics metrics;
    @Autowired
    private MeterRegistry meters;
    @Autowired
    private JdbcTemplate sql;
    @Autowired
    private DBOS dbos;

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        platform(registry, "saga_it");
    }

    @Test
    void silentPartnerIsAskedAndNoOtherPartnerIsTried() throws Exception {
        String id = id(create("it-key", "idem-silent-01", body("700", "TEST-SILENT-1", "FAMILY", "Asha Rao"))
                .andExpect(status().isAccepted())
                .andExpect(header().exists("Location"))
                .andExpect(jsonPath("$.status").value("CHECKING"))
                .andExpect(jsonPath("$.attempts[0].status").value("UNKNOWN")));
        JsonNode done = waitFor(id, "COMPLETED");
        assertThat(done.get("attempts")).hasSize(1);
        assertThat(done.get("attempts").get(0).get("statusChecks").asInt()).isEqualTo(2);
        assertThat(done.get("attempts").get(0).get("partnerReference").asString()).startsWith("ATLAS-BANK-");
        // One event for the attempt and one for the payout, written with the data they describe.
        assertThat(outbox.findByAggregateIdOrderByCreatedAt(UUID.fromString(id)))
                .extracting(OutboxEvent::getEventType).containsExactly("attempt.recorded", "payout.finished");
        create("it-key", "idem-silent-01", body("700", "TEST-SILENT-1", "FAMILY", "Asha Rao"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.id").value(id));
    }

    @Test
    void lostMessageIsCancelledBeforeTheNextRouteIsTried() throws Exception {
        String id = id(create("it-key", "idem-lost-0001", body("700", "TEST-LOST-1", "FAMILY", "Asha Rao"))
                .andExpect(status().isAccepted()));
        for (int i = 0; i < 100 && !payouts.findById(UUID.fromString(id)).orElseThrow().getStatus().isFinal(); i++) {
            Thread.sleep(100);
        }
        List<Attempt> tried = attempts.findByPayoutIdOrderByAttemptNo(UUID.fromString(id));
        assertThat(tried).hasSizeGreaterThanOrEqualTo(2);
        assertThat(tried.get(0).getStatus().name()).isEqualTo("SOFT_FAILED");
        assertThat(tried.get(0).getReasonText()).isEqualTo("Cancelled before it was received");
        assertThat(tried.get(1).getRouteId()).isNotEqualTo(tried.get(0).getRouteId());
    }

    private String held(String key) throws Exception {
        String id = id(create("it-key", key, body("700", "TEST-HELD-1", "FAMILY", "Asha Rao"))
                .andExpect(status().isAccepted()));
        waitFor(id, "HELD");
        return id;
    }

    private org.springframework.test.web.servlet.ResultActions resolve(String id, String json) throws Exception {
        return mvc.perform(post("/api/v1/admin/payouts/" + id + "/resolve").with(operator("operator"))
                .contentType(MediaType.APPLICATION_JSON).content(json));
    }

    @Test
    void operatorSettlesAHeldPayout() throws Exception {
        String id = held("idem-held-0001");
        metrics.refresh();
        assertThat(meters.get("corridor.payouts.held").gauge().value()).isGreaterThanOrEqualTo(1);
        mvc.perform(get("/api/v1/admin/payouts/held")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/admin/payouts/held").with(operator("viewer"))).andExpect(status().isForbidden());
        String list = mvc.perform(get("/api/v1/admin/payouts/held").with(operator("operator")))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        JsonNode mine = null;
        for (JsonNode node : JSON.readTree(list)) {
            mine = node.get("payoutId").asString().equals(id) ? node : mine;
        }
        assertThat(mine).isNotNull();
        assertThat(mine.get("messageId").asString()).isEqualTo(id.replace("-", "") + "-1");
        assertThat(mine.get("statusChecks").asInt()).isEqualTo(3);
        assertThat(mine.get("amountCurrency").asString()).isEqualTo("EUR");

        resolve(id, "{\"outcome\":\"MAYBE\",\"reason\":\"x\"}").andExpect(status().isBadRequest());
        resolve(id, "{\"outcome\":\"SETTLED\"}").andExpect(status().isBadRequest());
        String settled = "{\"outcome\":\"SETTLED\",\"reason\":\"Seen on the statement\",\"partnerReference\":\"STMT-9\"}";
        resolve(id, settled).andExpect(status().isAccepted()).andExpect(jsonPath("$.resolvedBy").value("ops-anna"));
        JsonNode done = waitFor(id, "COMPLETED");
        assertThat(done.get("attempts").get(0).get("partnerReference").asString()).isEqualTo("STMT-9");
        resolve(id, settled).andExpect(status().isAccepted()); // the same finding again changes nothing
        resolve(id, "{\"outcome\":\"NOT_SENT\",\"reason\":\"other\"}").andExpect(status().isConflict());
        assertThat(outbox.findByAggregateIdOrderByCreatedAt(UUID.fromString(id))).hasSize(2);
    }

    @Test
    void operatorFindsThatNothingWasSent() throws Exception {
        String id = held("idem-held-0002");
        resolve(id, "{\"outcome\":\"NOT_SENT\",\"reason\":\"The partner has no trace of it\"}")
                .andExpect(status().isAccepted());
        assertThat(waitFor(id, "FAILED").get("failureReason").asString())
                .contains("an operator confirmed it was not paid");
        resolve(UUID.randomUUID().toString(), "{\"outcome\":\"NOT_SENT\",\"reason\":\"x\"}")
                .andExpect(status().isNotFound());
        String done = id(create("it-key", "idem-held-0003", body("700", "TEST-CLOSED-1", "FAMILY", "Asha Rao")));
        resolve(done, "{\"outcome\":\"SETTLED\",\"reason\":\"x\"}").andExpect(status().isConflict());
    }

    /** A payout as it is stored when the service stops right after it marked the attempt as sent. */
    private Payout stoppedAfterSent(String key, boolean sent) {
        Instant longAgo = Instant.now().minus(1, ChronoUnit.HOURS);
        Payout payout = payouts.save(new Payout("merchant-it", key, "hash", new BigDecimal("700.00"), "INR", "EUR",
                "FAMILY", "STANDARD", "Asha Rao", "DE89370400440532013000", longAgo));
        if (sent) {
            RouteDecision decision = decisions.save(new RouteDecision(payout.getId(), 1, "v", "bandit",
                    "atlas-swift", "{}", false, "{}", longAgo));
            Attempt attempt = attempts.save(new Attempt(payout.getId(), decision.getId(), 1, "atlas-swift",
                    payout.getId().toString().replace("-", "") + "-1", longAgo));
            sql.update("UPDATE payouts.attempt SET status = 'SENT' WHERE id = ?", attempt.getId());
        }
        return payout;
    }

    @Test
    void sweepPicksUpPayoutsThatWereLeftBehind() throws Exception {
        Payout neverStarted = stoppedAfterSent("idem-sweep-01", false);
        Payout afterSent = stoppedAfterSent("idem-sweep-02", true);
        metrics.refresh();
        assertThat(meters.get("corridor.payouts.stuck").gauge().value()).isEqualTo(2);
        assertThat(sagas.sweep()).isEqualTo(2);
        for (Payout payout : List.of(neverStarted, afterSent)) {
            for (int i = 0; i < 100 && !payouts.findById(payout.getId()).orElseThrow().getStatus().isFinal(); i++) {
                Thread.sleep(100);
            }
            assertThat(payouts.findById(payout.getId()).orElseThrow().getStatus().isFinal()).isTrue();
        }
        // It was marked as sent, so the partner was asked first instead of being paid again.
        assertThat(attempts.findByPayoutIdOrderByAttemptNo(afterSent.getId()).get(0).getStatusChecks()).isPositive();
        assertThat(sagas.sweep()).isZero();
    }

    @Test
    void aLongRefusalTextStillFitsTheTable() {
        Payout payout = stoppedAfterSent("idem-long-text", false);
        payout.finish(PayoutStatus.FAILED, "Rejected by atlas-bank: " + "x".repeat(600), Instant.now());
        payouts.saveAndFlush(payout);
        assertThat(payouts.findById(payout.getId()).orElseThrow().getFailureReason())
                .startsWith("Rejected by atlas-bank: x").hasSize(256);
    }

    @Test
    void sweepRestartsABrokenSagaAndRepeatsALostResolution() throws Exception {
        String broken = held("idem-broken-01");
        dbos.cancelWorkflow(broken);
        sql.update("UPDATE payouts.payout SET status = 'CHECKING', updated_at = now() - interval '1 hour' WHERE id = ?",
                UUID.fromString(broken));
        assertThat(sagas.sweep()).isEqualTo(1);
        waitFor(broken, "HELD");
        // The finding was stored but never reached the saga, and the replica that ran it is gone.
        resolutions.save(new HeldResolution(UUID.fromString(broken), HeldResolution.SETTLED, "statement", "R-1",
                "ops-anna", Instant.now().minus(1, ChronoUnit.HOURS)));
        assertThat(sagas.sweep()).isEqualTo(1);
        waitFor(broken, "COMPLETED");
        assertThat(attempts.findByPayoutIdOrderByAttemptNo(UUID.fromString(broken))).hasSize(1);
    }

    @Test
    void theSameKeySentManyTimesAtOncePaysOnce() throws Exception {
        String json = body("321", "DE89370400440532013000", "FAMILY", "Asha Rao");
        Set<String> ids = new HashSet<>();
        try (var pool = Executors.newFixedThreadPool(8)) {
            Callable<String> call = () -> id(create("it-key", "idem-race-0001", json));
            for (Future<String> answer : pool.invokeAll(java.util.Collections.nCopies(16, call))) {
                ids.add(answer.get());
            }
        }
        assertThat(ids).hasSize(1);
        assertThat(sql.queryForObject("SELECT count(*) FROM payouts.payout WHERE idempotency_key = 'idem-race-0001'",
                Integer.class)).isEqualTo(1);
        assertThat(payouts.findById(UUID.fromString(ids.iterator().next())).orElseThrow().getStatus())
                .isNotEqualTo(PayoutStatus.HELD);
    }
}
