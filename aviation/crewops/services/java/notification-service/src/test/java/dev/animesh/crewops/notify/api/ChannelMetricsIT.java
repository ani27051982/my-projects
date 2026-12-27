// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import dev.animesh.crewops.notify.channel.Channel;
import dev.animesh.crewops.notify.channel.ResilientChannel;
import dev.animesh.crewops.notify.support.IntegrationTestBase;

/** The relay sends through the protected channel, and its breaker state is on actuator. */
class ChannelMetricsIT extends IntegrationTestBase {

    @Autowired
    Channel channel;

    @Test
    void theRelayUsesTheProtectedChannelAndItsStateIsExported() throws Exception {
        assertThat(channel).isInstanceOf(ResilientChannel.class);
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isOk())
                .andExpect(content().string(containsString("resilience4j_circuitbreaker_state")))
                .andExpect(content().string(containsString("name=\"crew-channel\"")))
                .andExpect(content().string(containsString("resilience4j_bulkhead_available_concurrent_calls")))
                .andExpect(content().string(containsString(
                        "outcome=\"dlq\",service=\"notification-service\",topic=\"roster.changed.v1\"")))
                .andExpect(content().string(containsString(
                        "outcome=\"dlq\",service=\"notification-service\",topic=\"briefing.ready.v1\"")));
        mvc.perform(get("/actuator/circuitbreakers")).andExpect(status().isOk())
                .andExpect(jsonPath("$.circuit_breakers['crew-channel'].state").value("CLOSED"));
    }
}
