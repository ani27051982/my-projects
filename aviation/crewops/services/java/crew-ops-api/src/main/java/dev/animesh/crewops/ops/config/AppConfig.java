// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.config;

import java.time.Clock;

import org.springframework.boot.restclient.RestClientCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.client.RestClient;

import dev.animesh.crewops.ops.client.HttpRosterGateway;
import dev.animesh.crewops.ops.client.MlflowClient;
import dev.animesh.crewops.ops.client.RestMlflowClient;
import dev.animesh.crewops.ops.client.RosterGateway;

@Configuration(proxyBeanMethods = false)
public class AppConfig {

    @Bean
    Clock clock() {
        return Clock.systemUTC();
    }

    @Bean
    RosterGateway rosterGateway(RestClient.Builder builder, OpsProperties props) {
        return new HttpRosterGateway(builder.clone(), props.rosterBaseUrl(), props.rosterServiceToken());
    }

    @Bean
    MlflowClient mlflowClient(RestClient.Builder builder, OpsProperties props) {
        return new RestMlflowClient(builder.clone(), props.mlflowBaseUrl());
    }

    @Bean
    RestClientCustomizer userAgent() {
        return b -> b.defaultHeader("User-Agent", "crew-ops-api");
    }
}
