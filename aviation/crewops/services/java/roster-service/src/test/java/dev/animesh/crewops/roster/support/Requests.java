// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.support;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import org.springframework.http.MediaType;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

/** Request helpers for the roster API tests. */
public final class Requests {

    private Requests() {
    }

    public static JwtRequestPostProcessor scheduler() {
        return jwt().jwt(j -> j.claim("preferred_username", "sched-sam"))
                .authorities(new SimpleGrantedAuthority("ROLE_scheduler"));
    }

    public static JwtRequestPostProcessor viewer() {
        return jwt().authorities(new SimpleGrantedAuthority("ROLE_viewer"));
    }

    public static MockHttpServletRequestBuilder apply(String body) {
        return post("/rosters/apply").contentType(MediaType.APPLICATION_JSON).content(body).with(scheduler());
    }

    public static MockHttpServletRequestBuilder check(String body) {
        return post("/rosters/check").contentType(MediaType.APPLICATION_JSON).content(body).with(scheduler());
    }

    public static String body(String optionId, long expectedVersion, String changesJson) {
        return """
                {"option_id": "%s", "scenario_id": "sc-1", "expected_version": %d, "approved_by": "ops-anna",
                 "changes": %s}""".formatted(optionId, expectedVersion, changesJson);
    }

    public static String reserve(String pairing, String crew, String reserve) {
        return """
                [{"type": "RESERVE", "pairing_id": "%s", "crew_id": "%s", "other_crew_id": "%s"}]"""
                .formatted(pairing, crew, reserve);
    }
}
