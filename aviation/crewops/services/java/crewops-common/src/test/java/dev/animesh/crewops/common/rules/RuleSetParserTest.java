// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.rules;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.LocalTime;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.common.testing.ContractFiles;

class RuleSetParserTest {

    @Test
    void bundledCopyIsIdenticalToTheSharedRuleFile() {
        RuleSet shared = RuleSetParser.parse(ContractFiles.read(ContractFiles.rulesFile()));
        assertThat(RuleSetParser.bundledDefault()).isEqualTo(shared);
    }

    @Test
    void parsesEveryRuleType() {
        RuleSet rs = RuleSetParser.bundledDefault();
        assertThat(rs.ruleSetId()).isEqualTo("faa-part117-simplified");
        assertThat(rs.version()).isEqualTo(1);
        assertThat(rs.key()).isEqualTo("faa-part117-simplified:1");
        assertThat(rs.reportBeforeDepartureMinutes()).isEqualTo(60);
        assertThat(rs.releaseAfterArrivalMinutes()).isEqualTo(30);
        assertThat(rs.rules()).extracting(Rule::code)
                .containsExactly("FDP_MAX", "FLIGHT_TIME_MAX", "MIN_REST", "FDP_168H", "FLIGHT_TIME_672H");
        Rule.FdpMaxTable fdp = (Rule.FdpMaxTable) rs.rules().getFirst();
        assertThat(fdp.bands()).hasSize(10);
        assertThat(fdp.bands().get(2).limitFor(5)).isEqualTo(11.5);
        Rule.FlightTimeMaxTable ft = (Rule.FlightTimeMaxTable) rs.rules().get(1);
        assertThat(ft.bands().getLast().contains(LocalTime.of(23, 59))).isTrue();
        assertThat(ft.bands().getLast().contains(LocalTime.of(19, 59))).isFalse();
        assertThat(rs.rules().get(2)).isEqualTo(new Rule.MinRest("MIN_REST", 10));
        assertThat(rs.rules().get(3)).isEqualTo(new Rule.CumulativeFdp("FDP_168H", 168, 60));
        assertThat(rs.rules().get(4)).isEqualTo(new Rule.CumulativeFlightTime("FLIGHT_TIME_672H", 672, 100));
    }

    @Test
    void rejectsUnknownRuleType() {
        String json = """
                {"rule_set_id":"x","version":2,"report_before_departure_minutes":60,
                 "release_after_arrival_minutes":30,"rules":[{"code":"NEW","type":"moon_phase"}]}""";
        assertThatThrownBy(() -> RuleSetParser.parse(json)).hasMessageContaining("moon_phase");
    }

    @Test
    void rejectsMissingFields() {
        assertThatThrownBy(() -> RuleSetParser.parse("{\"rule_set_id\":\"x\"}")).hasMessageContaining("rules");
        assertThatThrownBy(() -> RuleSetParser.parse("""
                {"rule_set_id":"x","version":null,"report_before_departure_minutes":60,
                 "release_after_arrival_minutes":30,"rules":[]}""")).hasMessageContaining("version");
        assertThatThrownBy(() -> RuleSetParser.parse("""
                {"rule_set_id":" ","version":1,"report_before_departure_minutes":60,
                 "release_after_arrival_minutes":30,"rules":[]}""")).isInstanceOf(IllegalArgumentException.class);
    }
}
