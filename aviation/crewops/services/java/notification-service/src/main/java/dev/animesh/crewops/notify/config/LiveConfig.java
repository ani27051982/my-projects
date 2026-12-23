// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.web.socket.config.annotation.EnableWebSocket;
import org.springframework.web.socket.config.annotation.WebSocketConfigurer;
import org.springframework.web.socket.config.annotation.WebSocketHandlerRegistry;

import dev.animesh.crewops.notify.live.LiveSocketHandler;

/** Registers the console's live feed at /ws/notifications (plain WebSocket, JSON text messages). */
@Configuration(proxyBeanMethods = false)
@EnableWebSocket
public class LiveConfig implements WebSocketConfigurer {

    private final LiveSocketHandler handler;
    private final NotifyProperties props;

    public LiveConfig(LiveSocketHandler handler, NotifyProperties props) {
        this.handler = handler;
        this.props = props;
    }

    @Override
    public void registerWebSocketHandlers(WebSocketHandlerRegistry registry) {
        registry.addHandler(handler, LiveSocketHandler.PATH)
                .setAllowedOriginPatterns(props.live().allowedOrigins().toArray(String[]::new));
    }
}
