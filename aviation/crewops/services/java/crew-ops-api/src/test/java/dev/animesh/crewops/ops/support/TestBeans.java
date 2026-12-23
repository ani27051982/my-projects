// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.support;

import org.apache.kafka.clients.admin.NewTopic;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;

import dev.animesh.crewops.common.events.Topics;

@TestConfiguration(proxyBeanMethods = false)
public class TestBeans {

    @Bean
    @Primary
    FakeRosterGateway fakeRosterGateway() {
        return new FakeRosterGateway();
    }

    @Bean
    @Primary
    RecordingMlflow recordingMlflow() {
        return new RecordingMlflow();
    }

    @Bean
    KafkaAdmin.NewTopics topics() {
        return new KafkaAdmin.NewTopics(
                topic(Topics.RISK_ITEMS), topic(Topics.RECOVERY_REQUESTED), topic(Topics.RECOVERY_OPTIONS),
                topic(Topics.RULES_CHANGED), topic(Topics.BRIEFING_READY));
    }

    private static NewTopic topic(String name) {
        return TopicBuilder.name(name).partitions(1).replicas(1).build();
    }
}
