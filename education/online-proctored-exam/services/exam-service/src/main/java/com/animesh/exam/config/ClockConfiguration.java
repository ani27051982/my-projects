// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import java.time.Clock;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

@Configuration
public class ClockConfiguration {
    @Bean
    Clock clock() { return Clock.systemUTC(); }

    /**
     * A thread for each timer. The usual single one would stand still while the outbox waits for a Kafka
     * that is away, and attempts have to close when their time is over.
     */
    @Bean
    ThreadPoolTaskScheduler taskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(2);
        scheduler.setThreadNamePrefix("timer-");
        return scheduler;
    }
}
