// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;
import org.springframework.transaction.support.TransactionTemplate;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.roster.config.RosterProperties;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.support.IntegrationTestBase;

/** Two pods poll the same outbox table: roster changes must still reach Kafka in version order. */
class OutboxOrderIT extends IntegrationTestBase {

    @Autowired
    RosterRepository repo;

    @Autowired
    TransactionTemplate tx;

    @Test
    void whileOnePodIsStillSendingTheOtherSendsNothingNewer() throws Exception {
        List<String> sent = new CopyOnWriteArrayList<>();
        CountDownLatch sending = new CountDownLatch(1);
        CompletableFuture<SendResult<String, String>> slow = new CompletableFuture<>();
        repo.insertOutbox("t", "roster", "{\"v\": 1}");

        CompletableFuture<Integer> podA = CompletableFuture.supplyAsync(() -> relay(sent, () -> {
            sending.countDown();
            return slow;
        }).relay());
        assertThat(sending.await(10, TimeUnit.SECONDS)).isTrue();
        repo.insertOutbox("t", "roster", "{\"v\": 2}");
        OutboxRelay podB = relay(sent, () -> CompletableFuture.completedFuture(null));

        assertThat(podB.relay()).as("pod A holds the relay").isZero();
        slow.complete(null);
        assertThat(podA.get(10, TimeUnit.SECONDS)).isEqualTo(1);
        assertThat(podB.relay()).isEqualTo(1);
        assertThat(sent).containsExactly("{\"v\": 1}", "{\"v\": 2}");
    }

    @SuppressWarnings("unchecked")
    private OutboxRelay relay(List<String> sent,
                              java.util.function.Supplier<CompletableFuture<SendResult<String, String>>> answer) {
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        when(kafka.send(anyString(), anyString(), any())).thenAnswer(call -> {
            sent.add(call.getArgument(2));
            return answer.get();
        });
        var props = new RosterProperties("t", false, Duration.ofHours(24), null,
                new RosterProperties.Outbox(true, 10, Duration.ofSeconds(20)));
        return new OutboxRelay(repo, kafka, tx, props, new SimpleMeterRegistry());
    }
}
