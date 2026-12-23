// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.config.CorridorProperties;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.time.Duration;
import org.springframework.boot.http.client.ClientHttpRequestFactoryBuilder;
import org.springframework.boot.http.client.HttpClientSettings;
import org.springframework.boot.ssl.SslBundles;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.io.ResourceLoader;
import org.springframework.web.client.RestClient;

/** Chooses the connector and wraps it in the guards. The rest of the service sees only the guards. */
@Configuration
public class PartnerConfiguration {
    @Bean
    GuardedPartnerAdapter partnerAdapter(PartnerProperties settings, CorridorProperties corridor,
            CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads, RestClient.Builder builder,
            SslBundles bundles, ResourceLoader resources) {
        PartnerAdapter connector = switch (settings.mode()) {
            case "simulated" -> new SimulatedPartnerAdapter(corridor);
            case "http" -> new HttpPartnerAdapter(settings.urls(),
                    client(builder, settings.sendTimeout(), settings, bundles),
                    client(builder, settings.statusTimeout(), settings, bundles),
                    MessageSigner.load(settings.signing(), resources));
            default -> throw new IllegalStateException("Unknown corridor.partners.mode " + settings.mode());
        };
        return new GuardedPartnerAdapter(connector, breakers, bulkheads, settings);
    }

    /** The JDK client, because it tells a failed connection apart from a lost answer. */
    private static RestClient client(RestClient.Builder builder, Duration limit, PartnerProperties settings,
            SslBundles bundles) {
        HttpClientSettings http = HttpClientSettings.defaults()
                .withConnectTimeout(Duration.ofSeconds(2)).withReadTimeout(limit);
        if (!settings.sslBundle().isBlank()) {
            http = http.withSslBundle(bundles.getBundle(settings.sslBundle()));
        }
        return builder.clone().requestFactory(ClientHttpRequestFactoryBuilder.jdk().build(http)).build();
    }
}
