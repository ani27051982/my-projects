// Author: Animesh Kumar Dubey
package com.animesh.payments.config;

import java.time.Clock;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

@Configuration
public class ClockConfig {
    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    /**
     * A thread for each timer. The usual single one would stand still while the outbox waits for a Kafka
     * that is away, and payouts that stopped halfway have to be picked up in time.
     */
    @Bean
    ThreadPoolTaskScheduler taskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(4);
        scheduler.setThreadNamePrefix("timer-");
        return scheduler;
    }
}
