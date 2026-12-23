// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.util.concurrent.CompletableFuture;

import org.junit.jupiter.api.Test;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;

import dev.animesh.crewops.ops.domain.UpstreamException;

class RecoveryRequestPublisherTest {

    @SuppressWarnings("unchecked")
    private final KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
    private final RecoveryRequestPublisher publisher = new RecoveryRequestPublisher(kafka, Clock.systemUTC());

    @Test
    void aFailedSendIsAnUpstreamError() {
        when(kafka.send(anyString(), anyString(), anyString()))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("broker down")));
        assertThatThrownBy(() -> publisher.rulesChanged("rs", 2, "rita")).isInstanceOf(UpstreamException.class);
    }

    @Test
    void anInterruptedSendKeepsTheInterruptFlag() {
        when(kafka.send(anyString(), anyString(), anyString())).thenReturn(new CompletableFuture<SendResult<String, String>>());
        Thread.currentThread().interrupt();
        try {
            assertThatThrownBy(() -> publisher.rulesChanged("rs", 2, "rita")).isInstanceOf(UpstreamException.class);
            assertThat(Thread.currentThread().isInterrupted()).isTrue();
        } finally {
            Thread.interrupted();
        }
    }
}
