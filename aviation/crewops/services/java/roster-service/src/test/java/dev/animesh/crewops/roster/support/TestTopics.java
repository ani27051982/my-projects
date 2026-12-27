// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.support;

import org.apache.kafka.clients.admin.NewTopic;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.kafka.config.TopicBuilder;

import dev.animesh.crewops.common.events.Topics;

/** Creates the topics up front so consumers are assigned partitions without waiting. */
@TestConfiguration(proxyBeanMethods = false)
public class TestTopics {

    @Bean
    NewTopic rosterChanged() {
        return TopicBuilder.name(Topics.ROSTER_CHANGED).partitions(1).replicas(1).build();
    }

    @Bean
    NewTopic rulesChanged() {
        return TopicBuilder.name(Topics.RULES_CHANGED).partitions(1).replicas(1).build();
    }

    @Bean
    NewTopic rulesChangedDeadLetters() {
        return TopicBuilder.name(Topics.RULES_CHANGED + ".dlq").partitions(1).replicas(1).build();
    }

    @Bean
    RosterFixture rosterFixture(org.springframework.jdbc.core.simple.JdbcClient jdbc) {
        return new RosterFixture(jdbc);
    }
}
