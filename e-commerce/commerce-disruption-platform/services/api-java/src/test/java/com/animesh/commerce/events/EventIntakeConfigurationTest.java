// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

class EventIntakeConfigurationTest {
    @Test
    void aTimerThatWaitsDoesNotStopTheOthers() throws Exception {
        ThreadPoolTaskScheduler timers = new EventIntakeConfiguration().taskScheduler();
        timers.initialize();
        CountDownLatch kafkaIsAway = new CountDownLatch(1);
        try {
            for (int waiting = 1; waiting < 4; waiting++) {
                timers.submit(() -> kafkaIsAway.await(20, TimeUnit.SECONDS));
            }
            timers.submit(() -> { }).get(10, TimeUnit.SECONDS);
        } finally {
            kafkaIsAway.countDown();
            timers.shutdown();
        }
    }
}
