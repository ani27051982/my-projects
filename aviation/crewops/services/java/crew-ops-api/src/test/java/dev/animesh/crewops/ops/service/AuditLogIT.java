// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import dev.animesh.crewops.common.audit.HashChain;
import dev.animesh.crewops.ops.domain.AuditEntry;
import dev.animesh.crewops.ops.support.IntegrationTestBase;

class AuditLogIT extends IntegrationTestBase {

    @Autowired
    AuditLog audit;

    private void seed() {
        audit.append("ops-anna", "SCENARIO_OPENED", "sc-1", Map.of("crew_ids", List.of("C-2", "C-1"), "cost", 120.5));
        audit.append("ops-bob", "SCENARIO_APPLIED", "sc-1", Map.of("option_id", "opt-1", "roster_version", 119));
        audit.append("system", "NOTE", "sc-2", null);
    }

    @Test
    void appendsAChainStartingAtSixtyFourZeros() {
        seed();
        List<AuditEntry> rows = audit.latest(10, null);
        assertThat(rows).hasSize(3);
        assertThat(rows.getLast().prevHash()).isEqualTo(HashChain.GENESIS);
        assertThat(rows.get(1).prevHash()).isEqualTo(rows.getLast().hash());
        assertThat(rows.getFirst().prevHash()).isEqualTo(rows.get(1).hash());
        assertThat(audit.verify().valid()).isTrue();
        assertThat(audit.verify().rows()).isEqualTo(3);
        assertThat(audit.latest(10, "sc-1")).hasSize(2);
    }

    @Test
    void tamperingWithAStoredRowBreaksTheChain() {
        seed();
        long second = jdbc.sql("SELECT id FROM ops.audit_event ORDER BY id OFFSET 1 LIMIT 1").query(Long.class).single();
        jdbc.sql("UPDATE ops.audit_event SET detail = jsonb_set(detail, '{roster_version}', '120') WHERE id = ?")
                .param(second).update();

        var status = audit.verify();
        assertThat(status.valid()).isFalse();
        assertThat(status.brokenAt()).isEqualTo(second);
        assertThat(status.rows()).isEqualTo(3);
    }

    @Test
    void aRewrittenHashIsCaughtByTheNextLink() {
        seed();
        long first = jdbc.sql("SELECT min(id) FROM ops.audit_event").query(Long.class).single();
        jdbc.sql("UPDATE ops.audit_event SET actor = 'mallory', hash = ? WHERE id = ?")
                .params(HashChain.sha256Hex("forged"), first).update();
        assertThat(audit.verify().brokenAt()).isEqualTo(first);
    }

    @Test
    void auditIsReadableOverHttp() throws Exception {
        seed();
        mvc.perform(get("/api/v1/audit").param("subject", "sc-1").with(viewer()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].action").value("SCENARIO_APPLIED"))
                .andExpect(jsonPath("$[0].detail.roster_version").value(119));
        mvc.perform(get("/api/v1/audit/verify").with(viewer()))
                .andExpect(jsonPath("$.valid").value(true))
                .andExpect(jsonPath("$.rows").value(3));
    }
}
