// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.live;

import java.io.IOException;
import java.time.Clock;
import java.time.Instant;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Component;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketSession;
import org.springframework.web.socket.handler.ConcurrentWebSocketSessionDecorator;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.notify.config.NotifyProperties;

/**
 * The open console WebSockets of this replica. Each notice goes to every socket as one JSON text
 * message {@code {"type": "roster.changed", "data": {...}}}; a heartbeat {@code {"type": "heartbeat"}}
 * goes out on a fixed beat so proxies keep the connection and the console can see it is alive. A
 * socket whose access token has expired is closed with code {@value #TOKEN_EXPIRED}, and the console
 * reconnects with a fresh token. Slow sockets cannot hold up the others: sends are buffered per
 * socket and a socket over its buffer or send-time limit is dropped.
 */
@Component
public class LiveHub {

    public static final int TOKEN_EXPIRED = 4401;
    private static final Logger log = LoggerFactory.getLogger(LiveHub.class);

    private final Map<String, WebSocketSession> sessions = new ConcurrentHashMap<>();
    private final Clock clock;
    private final NotifyProperties.Live props;
    private final Counter sent;
    private final Counter dropped;

    public LiveHub(Clock clock, NotifyProperties props, MeterRegistry meters) {
        this.clock = clock;
        this.props = props.live();
        this.sent = meters.counter("crewops.notify.live.messages", "result", "sent");
        this.dropped = meters.counter("crewops.notify.live.messages", "result", "dropped");
        meters.gaugeMapSize("crewops.notify.live.sessions", java.util.List.of(), sessions);
    }

    void add(WebSocketSession session) {
        sessions.put(session.getId(), new ConcurrentWebSocketSessionDecorator(session,
                (int) props.sendTimeLimit().toMillis(), props.bufferSizeLimit()));
    }

    void remove(WebSocketSession session) {
        sessions.remove(session.getId());
    }

    public int sessions() {
        return sessions.size();
    }

    /** Sends one notice to every open socket; {@code json} is the event as published on Kafka. */
    public void broadcast(String type, String json) {
        JsonNode data = EventJson.mapper().readTree(json);
        send(type, data);
    }

    void send(String type, JsonNode data) {
        ObjectNode notice = EventJson.mapper().createObjectNode();
        notice.put("type", type);
        notice.set("data", data);
        TextMessage message = new TextMessage(EventJson.write(notice));
        for (WebSocketSession session : Set.copyOf(sessions.values())) {
            try {
                session.sendMessage(message);
                sent.increment();
            } catch (IOException | RuntimeException e) {
                dropped.increment();
                sessions.remove(session.getId());
                log.info("live socket {} dropped: {}", session.getId(), e.getMessage());
                close(session, CloseStatus.SESSION_NOT_RELIABLE);
            }
        }
    }

    /** Heartbeat to every socket; closes the sockets whose token has expired first. */
    @Scheduled(fixedDelayString = "${crewops.notify.live.heartbeat:15s}")
    public void heartbeat() {
        Instant now = clock.instant();
        for (WebSocketSession session : Set.copyOf(sessions.values())) {
            if (session.getPrincipal() instanceof JwtAuthenticationToken jwt && jwt.getToken().getExpiresAt() != null
                    && !jwt.getToken().getExpiresAt().isAfter(now)) {
                sessions.remove(session.getId());
                close(session, new CloseStatus(TOKEN_EXPIRED, "access token expired"));
            }
        }
        ObjectNode beat = EventJson.mapper().createObjectNode();
        beat.put("at", now.toString());
        send("heartbeat", beat);
    }

    private static void close(WebSocketSession session, CloseStatus status) {
        try {
            session.close(status);
        } catch (IOException | RuntimeException e) {
            log.debug("closing live socket {} failed: {}", session.getId(), e.getMessage());
        }
    }
}
