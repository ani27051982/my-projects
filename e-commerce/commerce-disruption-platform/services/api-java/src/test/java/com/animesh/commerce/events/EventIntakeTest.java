// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;

import com.animesh.commerce.PlatformTest;
import com.animesh.commerce.casework.CaseService;
import com.animesh.commerce.casework.DisruptionCaseRepository;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataIntegrityViolationException;
import tools.jackson.databind.JsonNode;

/** Operational events from Kafka into cases and timelines. */
class EventIntakeTest extends PlatformTest {
    private static final String TOPIC = "commerce.operational-events";
    @Autowired private EventIntakeService intake;
    @Autowired private CaseEventRepository events;
    @Autowired private jakarta.validation.Validator validator;

    static String event(String tenant, String id, String correlation, Instant at) {
        return "{\"schemaVersion\":1,\"eventId\":\"" + id + "\",\"tenantId\":\"" + tenant + "\",\"source\":\"carrier\","
                + "\"disruptionType\":\"carrier_outage\",\"entityId\":\"hub-7\",\"summary\":\"Hub 7 closed\",\"occurredAt\":\""
                + at + "\"" + (correlation == null ? "" : ",\"correlationKey\":\"" + correlation + "\"") + "}";
    }

    @Test
    void eventsJoinAnOpenCaseOnceAndCarryTheirTriage() throws Exception {
        AGENT.put("assess", body -> EventAssessorTest.response());
        Instant now = Instant.now().minusSeconds(60);
        kafka.send(TOPIC, "s", event("t-ev", "e-1", "ship-1", now)).get();
        kafka.send(TOPIC, "s", event("t-ev", "e-1", "ship-1", now)).get();
        kafka.send(TOPIC, "s", event("t-ev", "e-2", "ship-1", now.plusSeconds(1))).get();
        await(() -> events.existsByTenantIdAndEventId("t-ev", "e-2"));
        JsonNode cases = json(get("/api/v1/cases", analyst("t-ev")));
        assertThat(cases.size()).isEqualTo(1);
        String id = cases.get(0).get("id").asString();
        get("/api/v1/cases/" + id + "/events", analyst("t-ev")).andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].eventId").value("e-1")).andExpect(jsonPath("$[0].urgency").value("urgent"))
                .andExpect(jsonPath("$[0].anomalous").value(true));

        // Once somebody has decided, a new event is news and opens a case of its own.
        post("/api/v1/cases/" + id + "/approvals", Map.of("decision", "REJECTED", "reason", "Known"), approver("t-ev"));
        kafka.send(TOPIC, "s", event("t-ev", "e-3", "ship-1", now)).get();
        await(() -> json(get("/api/v1/cases", analyst("t-ev"))).size() == 2);
    }

    @Test
    void relatedEventsThatArriveTogetherOpenOneCase() throws Exception {
        Instant now = Instant.now();
        try (ExecutorService pool = Executors.newFixedThreadPool(8)) {
            List<Callable<Boolean>> together = IntStream.range(0, 24)
                    .mapToObj(n -> (Callable<Boolean>) () -> intake.process(
                            intake.parse(event("t-together", "g-" + n, "ship-" + n % 2, now)), null))
                    .toList();
            for (Future<Boolean> stored : pool.invokeAll(together)) assertThat(stored.get()).isTrue();
        }
        assertThat(json(get("/api/v1/cases", analyst("t-together"))).size()).isEqualTo(2);
    }

    @Test
    void anAgentServiceThatHangsNeverHoldsUpTheIntake() throws Exception {
        AGENT.put("assess", body -> {
            try {
                Thread.sleep(3000);
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
            return 503;
        });
        kafka.send(TOPIC, "h", event("t-hang", "h-1", null, Instant.now())).get();
        await(() -> events.existsByTenantIdAndEventId("t-hang", "h-1"));
        assertThat(events.findAll().stream().filter(item -> item.getEventId().equals("h-1")).findFirst().orElseThrow()
                .getTriageUrgency()).isNull();
    }

    @Test
    void eventsThatCanNeverWorkGoToTheDeadLetterTopic() {
        Instant now = Instant.now();
        kafka.send(TOPIC, "bad", "{\"schemaVersion\":9}");
        assertThat(find(TOPIC + ".dlt", "{\"schemaVersion\":9}"::equals).headers().lastHeader("kafka_dlt-exception-message"))
                .isNotNull();
        for (String bad : new String[] {"no json", "null", "{\"schemaVersion\":1}",
                event("t", "old", null, now.minus(Duration.ofDays(8))), event("t", "future", null, now.plusSeconds(900))}) {
            assertThatThrownBy(() -> intake.parse(bad)).isInstanceOf(InvalidEventException.class);
        }
        assertThatThrownBy(() -> intake.parse("{\"schemaVersion\":1}")).hasMessageContaining("eventId, ");
    }

    @Test
    void theSameEventInTwoConsumersIsStoredOnce() {
        CaseEventRepository store = mock(CaseEventRepository.class);
        CaseService service = mock(CaseService.class);
        when(service.open(any())).thenAnswer(call -> call.getArgument(0));
        when(store.saveAndFlush(any())).thenThrow(new DataIntegrityViolationException("unique"));
        EventIntakeService racing = new EventIntakeService(mock(DisruptionCaseRepository.class), service, store, validator,
                JSON, Duration.ofDays(7), clock);
        String raw = event("t", "same", " ", Instant.now());
        assertThatThrownBy(() -> racing.process(racing.parse(raw), null))
                .isInstanceOf(EventIntakeService.DuplicateEventException.class);
        EventAssessor none = mock(EventAssessor.class);
        when(none.assess(any())).thenReturn(Optional.empty());
        new EventIntakeListener(racing, none).onEvent(raw); // logged, not retried
        CaseEvent entry = new CaseEvent("id", "case", "t", "e", "carrier", "carrier_outage", "hub", "s", Instant.EPOCH);
        assertThat(entry.getId() + entry.getCaseId() + entry.getTenantId() + entry.getAssessedBy()).isEqualTo("idcasetnull");
    }
}
