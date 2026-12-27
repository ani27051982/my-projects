// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.ops.domain.BadRequestException;
import dev.animesh.crewops.ops.domain.ChangeRequest;
import dev.animesh.crewops.ops.domain.ScenarioStatus;

class DomainTest {

    @Test
    void subjectSplitsAtTheLastColon() {
        assertThat(ChangeRequest.split("models:/delay:7")).containsExactly("models:/delay", "7");
        assertThatThrownBy(() -> ChangeRequest.split(null)).isInstanceOf(BadRequestException.class);
    }

    @Test
    void onlyRequestedAndReadyScenariosTakeAnAnswer() {
        assertThat(ScenarioStatus.REQUESTED.awaitsPlans()).isTrue();
        assertThat(ScenarioStatus.OPTIONS_READY.awaitsPlans()).isTrue();
        assertThat(ScenarioStatus.REJECTED.awaitsPlans()).isFalse();
        assertThat(ScenarioStatus.APPLIED.awaitsPlans()).isFalse();
    }

    @Test
    void canonicalRowIncludesEveryHashedField() {
        String row = AuditLog.canonical(Instant.parse("2026-03-02T12:00:00.123456Z"), "a", "b", "c", null);
        assertThat(row).isEqualTo("{\"action\":\"b\",\"actor\":\"a\",\"at\":\"2026-03-02T12:00:00.123456Z\",\"detail\":null,\"subject\":\"c\"}");
    }
}
