// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.api;

import static dev.animesh.crewops.roster.support.Requests.body;
import static dev.animesh.crewops.roster.support.Requests.reserve;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;

import dev.animesh.crewops.common.security.RealmRolesConverter;
import dev.animesh.crewops.roster.support.IntegrationTestBase;

/**
 * crew-ops-api calling with the Keycloak client-credentials token of its service account, shaped as
 * Keycloak issues it and mapped by the same converter as in production.
 */
class ServiceIdentityIT extends IntegrationTestBase {

    private static JwtRequestPostProcessor serviceAccount(String... roles) {
        return jwt().jwt(j -> j.subject("8d6f-service-account").claim("azp", "crew-ops-api")
                        .claim("preferred_username", "service-account-crew-ops-api")
                        .claim("realm_access", Map.of("roles", List.of(roles))))
                .authorities(RealmRolesConverter::authorities);
    }

    @Test
    void theServiceAccountTokenWithRoleSchedulerMayApply() throws Exception {
        mvc.perform(get("/rosters/version").with(serviceAccount("scheduler")))
                .andExpect(status().isOk())
                .andExpect(header().exists("X-Correlation-Id"));
        mvc.perform(post("/rosters/apply").with(serviceAccount("scheduler")).contentType(MediaType.APPLICATION_JSON)
                        .header("Idempotency-Key", "sa-1")
                        .content(body("sa-1", 100, reserve("P1", "C1", "R1"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.applied").value(true));
        // A service account without the role is refused.
        mvc.perform(post("/rosters/apply").with(serviceAccount("offline_access")).contentType(MediaType.APPLICATION_JSON)
                        .content(body("sa-2", 101, reserve("P1", "C1", "R1"))))
                .andExpect(status().isForbidden());
    }

    @Test
    void anIdempotencyKeyThatIsNotTheOptionIdIsRefused() throws Exception {
        mvc.perform(post("/rosters/apply").with(serviceAccount("scheduler")).contentType(MediaType.APPLICATION_JSON)
                        .header("Idempotency-Key", "something-else")
                        .content(body("sa-3", 100, reserve("P1", "C1", "R1"))))
                .andExpect(status().isBadRequest());
    }
}
