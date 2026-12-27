// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.live;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.io.IOException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketMessage;
import org.springframework.web.socket.WebSocketSession;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.notify.config.NotifyProperties;

class LiveHubTest {

    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();
    private final NotifyProperties props = new NotifyProperties("t", true, null, Duration.ofMinutes(30), null,
            new NotifyProperties.Live(true, Duration.ofSeconds(15), List.of("*"), Duration.ofSeconds(1), 1024,
                    List.of("controller")));
    private final LiveHub hub = new LiveHub(Clock.fixed(Instant.parse("2026-12-23T10:00:00Z"), ZoneOffset.UTC),
            props, meters);

    private static WebSocketSession session(String id) {
        WebSocketSession s = mock(WebSocketSession.class);
        when(s.getId()).thenReturn(id);
        when(s.isOpen()).thenReturn(true);
        return s;
    }

    @Test
    void aSocketThatFailsToTakeAMessageIsDroppedAndTheOthersStillGetIt() throws Exception {
        WebSocketSession good = session("good");
        WebSocketSession broken = session("broken");
        doThrow(new IOException("reset")).when(broken).sendMessage(any());
        doThrow(new IOException("already gone")).when(broken).close(any());
        LiveSocketHandler handler = new LiveSocketHandler(hub);
        handler.afterConnectionEstablished(good);
        handler.afterConnectionEstablished(broken);

        hub.broadcast("risk.items", "{\"run_id\": \"r-1\"}");

        verify(good).sendMessage(org.mockito.ArgumentMatchers.<WebSocketMessage<?>>argThat(m ->
                ((TextMessage) m).getPayload().equals("{\"type\":\"risk.items\",\"data\":{\"run_id\":\"r-1\"}}")));
        assertThat(hub.sessions()).isEqualTo(1);
        assertThat(meters.get("crewops.notify.live.messages").tag("result", "dropped").counter().count()).isEqualTo(1);

        handler.handleTextMessage(good, new TextMessage("ignored"));
        handler.handleTransportError(good, new IOException("x"));
        assertThat(hub.sessions()).isZero();
        handler.afterConnectionClosed(good, CloseStatus.NORMAL);
        assertThat(LiveFeedListener.type("roster.changed.v1")).isEqualTo("roster.changed");
        assertThat(LiveFeedListener.type("custom")).isEqualTo("custom");
    }
}
