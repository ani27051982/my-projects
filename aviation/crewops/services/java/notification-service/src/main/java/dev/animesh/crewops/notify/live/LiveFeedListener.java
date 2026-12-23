// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.live;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.Topics;

/**
 * Feeds the live sockets. Every replica has its own consumer group (a random suffix) so each one
 * sees every event for the consoles connected to it, starting from the latest offset: a console that
 * reconnects reloads the board over HTTP, it does not need a replay. The type sent is the topic
 * without its version, e.g. roster.changed; the data is the event as published.
 */
@Component
public class LiveFeedListener {

    public static final String ID = "live-feed";
    private static final Logger log = LoggerFactory.getLogger(LiveFeedListener.class);

    private final LiveHub hub;

    public LiveFeedListener(LiveHub hub) {
        this.hub = hub;
    }

    @KafkaListener(id = ID, idIsGroup = false, groupId = "${spring.application.name}-live-${random.uuid}",
            topics = {Topics.ROSTER_CHANGED, Topics.RISK_ITEMS, Topics.RECOVERY_OPTIONS, Topics.BRIEFING_READY},
            properties = "auto.offset.reset=latest", autoStartup = "${crewops.notify.live.enabled:true}")
    public void onEvent(ConsumerRecord<String, String> record) {
        if (hub.sessions() == 0) {
            return;
        }
        try {
            hub.broadcast(type(record.topic()), record.value());
        } catch (RuntimeException e) {
            log.warn("event from {} at offset {} not sent live: {}", record.topic(), record.offset(), e.getMessage());
        }
    }

    static String type(String topic) {
        return topic.endsWith(".v1") ? topic.substring(0, topic.length() - 3) : topic;
    }
}
