// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.live;

import org.springframework.stereotype.Component;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketSession;
import org.springframework.web.socket.handler.TextWebSocketHandler;

/**
 * /ws/notifications. Spring Security has already checked the JWT (from ?access_token=, because
 * browsers cannot set headers on a WebSocket) and the role before the upgrade; the handler only
 * registers the socket with the hub. Messages from the console are not needed and are ignored.
 */
@Component
public class LiveSocketHandler extends TextWebSocketHandler {

    public static final String PATH = "/ws/notifications";

    private final LiveHub hub;

    public LiveSocketHandler(LiveHub hub) {
        this.hub = hub;
    }

    @Override
    public void afterConnectionEstablished(WebSocketSession session) {
        hub.add(session);
    }

    @Override
    protected void handleTextMessage(WebSocketSession session, TextMessage message) {
        // The feed is one-way.
    }

    @Override
    public void afterConnectionClosed(WebSocketSession session, CloseStatus status) {
        hub.remove(session);
    }

    @Override
    public void handleTransportError(WebSocketSession session, Throwable exception) {
        hub.remove(session);
    }
}
