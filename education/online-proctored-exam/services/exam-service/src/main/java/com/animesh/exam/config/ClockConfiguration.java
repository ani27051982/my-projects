// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import java.time.Clock;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class ClockConfiguration {
    @Bean
    Clock clock() { return Clock.systemUTC(); }
}
