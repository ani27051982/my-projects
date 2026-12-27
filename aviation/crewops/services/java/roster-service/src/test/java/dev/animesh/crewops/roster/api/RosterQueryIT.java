// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.api;

import static dev.animesh.crewops.roster.support.Requests.body;
import static dev.animesh.crewops.roster.support.Requests.check;
import static dev.animesh.crewops.roster.support.Requests.reserve;
import static dev.animesh.crewops.roster.support.Requests.scheduler;
import static dev.animesh.crewops.roster.support.Requests.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.MediaType;

import dev.animesh.crewops.common.security.ServiceTokenFilter;
import dev.animesh.crewops.roster.support.IntegrationTestBase;

class RosterQueryIT extends IntegrationTestBase {

    @Autowired
    StringRedisTemplate redis;

    @Test
    void checkReturnsTheVerdictWithoutWriting() throws Exception {
        mvc.perform(check(body("chk-1", 100, reserve("P1", "C1", "R1"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.legal").value(true))
                .andExpect(jsonPath("$.applied").value(false))
                .andExpect(jsonPath("$.roster_version").value(100));
        mvc.perform(check(body("chk-2", 100, reserve("P1", "C1", "R2"))))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.violations[0].code").value("MIN_REST"));
        mvc.perform(check(body("chk-3", 7, reserve("P1", "C1", "R1"))))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.current_version").value(100));
        assertThat(fixture.version()).isEqualTo(100);
        assertThat(fixture.count("SELECT count(*) FROM roster.applied_option")).isZero();
    }

    @Test
    void versionCarriesAnEtagAndHonoursIfNoneMatch() throws Exception {
        mvc.perform(get("/rosters/version").with(viewer()))
                .andExpect(status().isOk())
                .andExpect(header().string("ETag", "\"100\""))
                .andExpect(jsonPath("$.version").value(100));
        mvc.perform(get("/rosters/version").header("If-None-Match", "\"100\"").with(viewer()))
                .andExpect(status().isNotModified());
    }

    @Test
    void dutyTotalsAreBuiltFromPostgresCachedInRedisAndRebuiltWhenUnreadable() throws Exception {
        redis.delete("crew:duty:C2");
        // as-of 2026-03-02T23:00Z = 18:00 New York: P2 reported 12:00, FDP 5 h, flight time 3 h.
        mvc.perform(get("/crews/C2/duty").with(scheduler()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.crew_id").value("C2"))
                .andExpect(jsonPath("$.fdp_hours_168h").value(5.0))
                .andExpect(jsonPath("$.flight_hours_672h").value(3.0))
                .andExpect(jsonPath("$.roster_version").value(100))
                .andExpect(jsonPath("$.last_release").exists());
        assertThat(redis.opsForValue().get("crew:duty:C2")).contains("\"fdp_hours_168h\":5.0");

        redis.opsForValue().set("crew:duty:C2", """
                {"crew_id":"C2","fdp_hours_168h":42.0,"flight_hours_672h":1.0,"last_release":null,"roster_version":9}""");
        mvc.perform(get("/crews/C2/duty").with(scheduler())).andExpect(jsonPath("$.fdp_hours_168h").value(42.0));

        redis.opsForValue().set("crew:duty:C2", "not json");
        mvc.perform(get("/crews/C2/duty").with(scheduler())).andExpect(jsonPath("$.fdp_hours_168h").value(5.0));

        redis.delete("crew:duty:R1");
        mvc.perform(get("/crews/R1/duty").with(scheduler()))
                .andExpect(jsonPath("$.fdp_hours_168h").value(0.0))
                .andExpect(jsonPath("$.last_release").isEmpty());
    }

    /** 168 h before the as-of (18:00 New York on 2 March) is 18:00 on 23 February. */
    @Test
    void dutyTotalsCountOnlyThePartInsideTheWindow() throws Exception {
        fixture.leg("W1", "JFK", "BOS", "2026-02-23T17:00", "2026-02-23T19:30");
        fixture.leg("W2", "BOS", "JFK", "2026-02-23T20:00", "2026-02-23T22:00");
        fixture.pairing("PW", "2026-02-23", "W1", "W2");
        fixture.assign("C2", "PW");
        redis.delete("crew:duty:C2");
        mvc.perform(get("/crews/C2/duty").with(scheduler()))
                .andExpect(jsonPath("$.fdp_hours_168h").value(9.0))
                .andExpect(jsonPath("$.flight_hours_672h").value(7.5));
    }

    @Test
    void unknownCrewIsNotFound() throws Exception {
        mvc.perform(get("/crews/NOBODY/duty").with(scheduler())).andExpect(status().isNotFound());
    }

    @Test
    void securityRequiresAServiceTokenOrAJwtWithTheRightRole() throws Exception {
        String applyBody = body("sec-1", 100, reserve("P1", "C1", "R1"));
        mvc.perform(get("/rosters/version")).andExpect(status().isUnauthorized());
        mvc.perform(get("/rosters/version").header(ServiceTokenFilter.HEADER, "wrong")).andExpect(status().isUnauthorized());
        mvc.perform(get("/rosters/version").header(ServiceTokenFilter.HEADER, "test-token")).andExpect(status().isOk());
        mvc.perform(post("/rosters/apply").contentType(MediaType.APPLICATION_JSON).content(applyBody).with(viewer()))
                .andExpect(status().isForbidden());
        mvc.perform(post("/rosters/apply").contentType(MediaType.APPLICATION_JSON).content(applyBody)
                        .header(ServiceTokenFilter.HEADER, "test-token"))
                .andExpect(status().isOk());
        mvc.perform(get("/actuator/health")).andExpect(status().isOk());
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isOk())
                .andExpect(content().string(org.hamcrest.Matchers.containsString(
                        "outcome=\"dlq\",service=\"roster-service\",topic=\"rules.changed.v1\"")));
        mvc.perform(get("/v3/api-docs")).andExpect(status().isOk());
    }
}
