// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;

import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/** Kafka is away: nothing listens on its port, and every send waits five seconds before it fails. */
@SpringBootTest(properties = {"spring.kafka.bootstrap-servers=127.0.0.1:9",
        "spring.kafka.producer.properties.max.block.ms=5000", "corridor.outbox.poll-interval=PT0.1S"})
class OutboxChannelsTest extends PlatformTest {
    @Autowired
    private JdbcTemplate sql;

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        platform(registry, "channels_it");
        registry.add("corridor.outbox.scheduler-enabled", () -> "true");
    }

    private void waiting(String channel, String destination, int minutes, int count) {
        for (int i = 0; i < count; i++) {
            sql.update("INSERT INTO payouts.outbox_event (id, aggregate_id, merchant_id, channel, destination, "
                    + "event_key, event_type, payload, status, next_attempt_at, created_at) VALUES (?, ?, 'm', ?, ?, "
                    + "'k', 'payout.finished', '{}', 'PENDING', now() - make_interval(mins => ?), now())",
                    UUID.randomUUID(), UUID.randomUUID(), channel, destination, minutes);
        }
    }

    @Test
    void webhooksGoOutWhileKafkaIsAway() throws Exception {
        CountDownLatch delivered = new CountDownLatch(1);
        HttpServer merchant = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        merchant.createContext("/hooks", exchange -> {
            exchange.sendResponseHeaders(204, -1);
            exchange.close();
            delivered.countDown();
        });
        merchant.start();
        try {
            waiting("KAFKA", "corridor.payout-events", 5, 120);
            Thread.sleep(500); // the first batch is on its way
            waiting("WEBHOOK", "http://127.0.0.1:" + merchant.getAddress().getPort() + "/hooks", 0, 1);
            assertThat(delivered.await(2, TimeUnit.SECONDS)).as("the webhook did not wait for Kafka").isTrue();
        } finally {
            merchant.stop(0);
        }
    }
}
