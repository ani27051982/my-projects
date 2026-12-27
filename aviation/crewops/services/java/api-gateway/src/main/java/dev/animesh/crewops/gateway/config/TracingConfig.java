// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.config;

import org.springframework.cloud.gateway.filter.headers.observation.DefaultGatewayObservationConvention;
import org.springframework.cloud.gateway.filter.headers.observation.GatewayContext;
import org.springframework.cloud.gateway.filter.headers.observation.GatewayObservationConvention;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.util.UriComponentsBuilder;

import io.micrometer.common.KeyValues;

/**
 * Keeps the query out of the traces. The gateway's own convention records the whole address of every routed
 * call as http.uri, and on /ws/** the query is the caller's access token.
 */
@Configuration(proxyBeanMethods = false)
public class TracingConfig {

    @Bean
    GatewayObservationConvention addressWithoutQuery() {
        return new DefaultGatewayObservationConvention() {
            @Override
            public KeyValues getHighCardinalityKeyValues(GatewayContext context) {
                return KeyValues.of("http.uri", UriComponentsBuilder.fromUri(context.getRequest().getURI())
                        .replaceQuery(null).build().toUriString());
            }
        };
    }
}
