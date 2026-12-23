// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.config;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.core.context.SecurityContextHolder;

import dev.animesh.crewops.common.security.ServiceTokenFilter;

/** X-Service-Token only counts when the Compose-only flag is on. */
class WorkloadIdentityTest {

    @AfterEach
    void clear() {
        SecurityContextHolder.clearContext();
    }

    private static RosterProperties props(boolean enabled) {
        return new RosterProperties("compose-token", enabled, Duration.ofHours(24), null,
                new RosterProperties.Outbox(false, 50, Duration.ofSeconds(5)));
    }

    private static MockHttpServletResponse call(ServiceTokenFilter filter) throws Exception {
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/rosters/version");
        request.addHeader(ServiceTokenFilter.HEADER, "compose-token");
        MockHttpServletResponse response = new MockHttpServletResponse();
        filter.doFilter(request, response, new MockFilterChain());
        return response;
    }

    @Test
    void withTheFlagOffTheSharedTokenSignsNobodyIn() throws Exception {
        call(SecurityConfig.serviceTokenFilter(props(false)));
        assertThat(SecurityContextHolder.getContext().getAuthentication()).isNull();
    }

    @Test
    void withTheFlagOnTheSharedTokenSignsTheServiceInAsScheduler() throws Exception {
        call(SecurityConfig.serviceTokenFilter(props(true)));
        assertThat(SecurityContextHolder.getContext().getAuthentication().getAuthorities())
                .extracting(Object::toString).containsExactly("ROLE_scheduler");
    }
}
