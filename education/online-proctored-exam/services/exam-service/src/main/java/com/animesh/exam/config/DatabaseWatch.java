// Author: Animesh Kumar Dubey
package com.animesh.exam.config;

import com.mongodb.connection.ServerDescription;
import com.mongodb.event.ClusterDescriptionChangedEvent;
import com.mongodb.event.ClusterListener;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.boot.mongodb.autoconfigure.MongoClientSettingsBuilderCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.stereotype.Component;

/**
 * Counts the MongoDB servers that this service can reach. When the main one stops, another takes over in
 * about ten seconds and saves only wait, so no failed call would tell the operators about it.
 */
@Component
public class DatabaseWatch implements ClusterListener {
    private final AtomicInteger unreachable = new AtomicInteger();
    private final AtomicInteger main = new AtomicInteger();

    public DatabaseWatch(MeterRegistry metrics) {
        Gauge.builder("exam.database.servers.unreachable", unreachable, AtomicInteger::get)
                .description("MongoDB servers without a connection").register(metrics);
        Gauge.builder("exam.database.main.server", main, AtomicInteger::get)
                .description("1 while there is a main MongoDB server that takes changes").register(metrics);
    }

    @Override
    public void clusterDescriptionChanged(ClusterDescriptionChangedEvent event) {
        var servers = event.getNewDescription().getServerDescriptions();
        unreachable.set((int) servers.stream().filter(server -> !server.isOk()).count());
        main.set(servers.stream().anyMatch(ServerDescription::isPrimary) ? 1 : 0);
    }

    @Configuration
    static class Listening {
        @Bean
        MongoClientSettingsBuilderCustomizer watchDatabase(DatabaseWatch watch) {
            return settings -> settings.applyToClusterSettings(cluster -> cluster.addClusterListener(watch));
        }
    }
}
