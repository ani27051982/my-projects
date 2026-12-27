// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.channel;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import java.util.List;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.notify.config.NotifyProperties;
import dev.animesh.crewops.notify.domain.CrewMessage;

/** The sandbox channel: its name, the unreachable crews, newest-first history and its 1,000-message cap. */
class SandboxChannelTest {

    private static final Instant NOW = Instant.parse("2026-03-02T12:00:00Z");

    private static SandboxChannel channel(String... failCrews) {
        return new SandboxChannel(new NotifyProperties("t", true, null, null,
                new NotifyProperties.Sandbox(List.of(failCrews)), null));
    }

    private static CrewMessage message(int n, String crew) {
        return CrewMessage.pending("m-" + n, crew, "opt-1", 119, "report " + n, NOW);
    }

    @Test
    void itIsTheSandboxChannelThatMessagesAreStoredUnder() {
        assertThat(channel().name()).isEqualTo(CrewMessage.SANDBOX).isEqualTo(message(1, "C-1").channel());
    }

    @Test
    void anUnreachableCrewIsADeliveryFailureAndIsNotRecorded() {
        SandboxChannel sandbox = channel("C-404");

        assertThatThrownBy(() -> sandbox.deliver(message(1, "C-404")))
                .isInstanceOf(DeliveryException.class)
                .hasMessageContaining("C-404");
        assertThat(sandbox.delivered()).isEmpty();
    }

    @Test
    void historyIsNewestFirstAndKeepsTheLastThousand() throws DeliveryException {
        SandboxChannel sandbox = channel();
        for (int n = 1; n <= 1_005; n++) {
            sandbox.deliver(message(n, "C-" + (n % 7)));
        }

        List<CrewMessage> delivered = sandbox.delivered();
        assertThat(delivered).hasSize(1_000);
        assertThat(delivered.getFirst().messageId()).isEqualTo("m-1005");
        assertThat(delivered.getLast().messageId()).as("the five oldest were dropped").isEqualTo("m-6");
    }
}
