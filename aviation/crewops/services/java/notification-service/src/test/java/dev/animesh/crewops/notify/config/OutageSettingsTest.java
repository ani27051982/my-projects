// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.config;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Test;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

import com.mongodb.MongoClientSettings;

/** While MongoDB is away the live heartbeat must go on. */
class OutageSettingsTest {

    @Test
    void aTimerThatWaitsDoesNotStopTheOthers() throws Exception {
        ThreadPoolTaskScheduler timers = new AppConfig().taskScheduler();
        timers.initialize();
        CountDownLatch mongoIsAway = new CountDownLatch(1);
        try {
            for (int waiting = 1; waiting < 3; waiting++) {
                timers.submit(() -> mongoIsAway.await(20, TimeUnit.SECONDS));
            }
            timers.submit(() -> { }).get(10, TimeUnit.SECONDS);
        } finally {
            mongoIsAway.countDown();
            timers.shutdown();
        }
    }

    @Test
    void aMissingMongoIsNoticedInSeconds() {
        MongoClientSettings.Builder settings = MongoClientSettings.builder();
        new AppConfig().mongoTimeout(Duration.ofSeconds(2)).customize(settings);
        assertThat(settings.build().getClusterSettings().getServerSelectionTimeout(TimeUnit.SECONDS)).isEqualTo(2);
    }
}
