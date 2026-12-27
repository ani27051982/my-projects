// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import dev.animesh.crewops.common.testing.ContractFiles;

/** Each Java event record serialises to JSON that its topic's schema accepts, and reads back equal. */
class EventSchemaTest {

    static final Instant NOW = Instant.parse("2026-03-02T12:00:00Z");

    static Stream<Arguments> samples() {
        return Stream.of(
                Arguments.of(Topics.RISK_ITEMS, new RiskItemsEvent("e1", NOW, "run-1", 0.6, List.of(
                        new RiskItem("r1", "C-041", "DUTY_BREACH", 0.82, "P-0412", List.of("L1", "L2"), "cl-1"),
                        new RiskItem("r2", "C-042", "MISSED_CONNECTION", 0.7, "P-0413", null, "cl-1")))),
                Arguments.of(Topics.RECOVERY_REQUESTED, new RecoveryRequested("e2", NOW, "sc-1", "cl-1",
                        List.of("r1"), List.of("C-041"), 60, 118)),
                Arguments.of(Topics.RECOVERY_OPTIONS, new RecoveryOptions("e3", NOW, "sc-1", 118L, "OPTIMAL", true, 1.5,
                        List.of("MIN_REST"), List.of(new RecoveryOption("opt-1", 1, 120.5, 0.8, 1,
                        List.of(Change.reserve("P-0412", "C-041", "R-007")), "Reserve R-007 covers P-0412")))),
                Arguments.of(Topics.ROSTER_CHANGED, new RosterChanged("e4", NOW, "opt-1", "sc-1", 119,
                        List.of("C-041", "R-007"), List.of(Change.reserve("P-0412", "C-041", "R-007"),
                        Change.swap("C-1", "P-1", "C-2", "P-2"), Change.deadhead("C-1", "L9", "P-1"),
                        Change.cancel("L3", "P-1")), Map.of("P-1", List.of("C-1")), "ops-anna")),
                Arguments.of(Topics.RULES_CHANGED, new RulesChanged("e5", NOW, "faa-part117-simplified", 2, "rules-bob")),
                Arguments.of(Topics.BRIEFING_READY, new BriefingReady("e6", NOW, "b-1", "shift-1", 3, true, false)));
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("samples")
    void serialisedSampleMatchesSchemaAndRoundTrips(String topic, Event event) {
        String json = EventJson.write(event);

        assertThat(ContractFiles.validateEvent(topic, json)).isEmpty();
        assertThat(EventJson.read(json, event.getClass())).isEqualTo(event);
    }

    @Test
    void fieldsAreSnakeCaseAndNullsAreOmitted() {
        String json = EventJson.write(Change.cancel("L3", "P-1"));
        assertThat(json).isEqualTo("{\"type\":\"CANCEL\",\"pairing_id\":\"P-1\",\"leg_id\":\"L3\"}");
        assertThat(EventJson.write(new RulesChanged("e", NOW, "rs", 1, null)))
                .contains("\"occurred_at\":\"2026-03-02T12:00:00Z\"").doesNotContain("approved_by");
    }

    @Test
    void schemaRejectsAPayloadMissingARequiredField() {
        assertThat(ContractFiles.validateEvent(Topics.RULES_CHANGED, "{\"event_id\":\"e\"}")).isNotEmpty();
    }

    @Test
    void readerIgnoresUnknownFields() {
        RulesChanged rc = EventJson.read("""
                {"event_id":"e","occurred_at":"2026-03-02T12:00:00Z","rule_set_id":"rs","version":3,"extra":1}""",
                RulesChanged.class);
        assertThat(rc.version()).isEqualTo(3);
        assertThat(EventJson.newEventId()).hasSize(36);
        assertThat(EventJson.mapper()).isNotNull();
    }

    @Test
    void optionsHavePlanOnlyWhenSolvedWithOptions() {
        RecoveryOption opt = new RecoveryOption("o", 1, 1, 0.5, null, List.of(), null);
        assertThat(new RecoveryOptions("e", NOW, "s", 118L, "FEASIBLE", null, null, null, List.of(opt)).hasPlan()).isTrue();
        assertThat(new RecoveryOptions("e", NOW, "s", 118L, "OPTIMAL", null, null, null, List.of()).hasPlan()).isFalse();
        assertThat(new RecoveryOptions("e", NOW, "s", 118L, "OPTIMAL", null, null, null, null).hasPlan()).isFalse();
        assertThat(new RecoveryOptions("e", NOW, "s", 118L, "NO_LEGAL_PLAN", null, null, null, List.of(opt)).hasPlan()).isFalse();
        assertThat(new RecoveryOptions("e", NOW, "s", 118L, "TIMEOUT_NO_PLAN", null, null, null, List.of()).undecided()).isTrue();
        assertThat(new RecoveryOptions("e", NOW, "s", 118L, "NO_LEGAL_PLAN", null, null, null, List.of()).undecided()).isFalse();
    }
}
