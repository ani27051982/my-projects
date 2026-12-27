// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.transaction.CannotCreateTransactionException;

class EventIntakeConfigurationTest {
    @Test
    void onlyAnOutageOfTheDatabaseIsWaitedOut() {
        for (Exception outage : List.of(new CannotCreateTransactionException("no connection"),
                new DataAccessResourceFailureException("connection lost"), new QueryTimeoutException("too slow"))) {
            assertThat(EventIntakeConfiguration.databaseAway(new IllegalStateException("listener", outage))).isTrue();
        }
        for (Exception other : List.of(new DataIntegrityViolationException("unique"), new InvalidEventException("bad"))) {
            assertThat(EventIntakeConfiguration.databaseAway(new IllegalStateException("listener", other))).isFalse();
        }
    }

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
