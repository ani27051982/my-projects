// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.Test;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

/** The outbox relay, the model promotions and the scenario sweep do not wait for each other. */
class TimersTest {

    @Test
    void aTimerThatWaitsDoesNotStopTheOthers() throws Exception {
        ThreadPoolTaskScheduler timers = new AppConfig().taskScheduler();
        timers.initialize();
        CountDownLatch kafkaIsAway = new CountDownLatch(1);
        try {
            for (int waiting = 1; waiting < 3; waiting++) {
                timers.submit(() -> kafkaIsAway.await(20, TimeUnit.SECONDS));
            }
            timers.submit(() -> { }).get(10, TimeUnit.SECONDS);
        } finally {
            kafkaIsAway.countDown();
            timers.shutdown();
        }
    }
}
