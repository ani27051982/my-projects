// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * How partners are reached. Mode {@code simulated} answers inside the process; mode {@code http}
 * sends signed ISO 20022 messages to the address of each partner, with mutual TLS when an SSL
 * bundle is named.
 */
@ConfigurationProperties("corridor.partners")
public record PartnerProperties(String mode, Map<String, String> urls, String sslBundle, Signing signing,
        Duration sendTimeout, Duration statusTimeout, int maxConcurrentSends, int maxConcurrentChecks,
        List<Duration> statusChecks, Breaker breaker) {
    public PartnerProperties {
        mode = mode == null || mode.isBlank() ? "simulated" : mode;
        urls = urls == null ? Map.of() : Map.copyOf(urls);
        sslBundle = sslBundle == null ? "" : sslBundle;
        sendTimeout = sendTimeout == null ? Duration.ofSeconds(5) : sendTimeout;
        statusTimeout = statusTimeout == null ? Duration.ofSeconds(5) : statusTimeout;
        maxConcurrentSends = maxConcurrentSends <= 0 ? 20 : maxConcurrentSends;
        maxConcurrentChecks = maxConcurrentChecks <= 0 ? 5 : maxConcurrentChecks;
        statusChecks = statusChecks == null || statusChecks.isEmpty()
                ? List.of(Duration.ofSeconds(5), Duration.ofSeconds(15), Duration.ofSeconds(30),
                        Duration.ofSeconds(60), Duration.ofMinutes(2), Duration.ofMinutes(5), Duration.ofMinutes(10))
                : List.copyOf(statusChecks);
        breaker = breaker == null ? new Breaker(0, 0, null) : breaker;
    }

    /** Where the signing key is: a PKCS12 file, or a SunPKCS11 configuration file for an HSM. */
    public record Signing(String type, String location, String password, String alias) {
        public Signing {
            type = type == null ? "PKCS12" : type;
            password = password == null ? "" : password;
        }
    }

    public record Breaker(int window, int minimumCalls, Duration openFor) {
        public Breaker {
            window = window <= 0 ? 20 : window;
            minimumCalls = minimumCalls <= 0 ? 20 : minimumCalls;
            openFor = openFor == null ? Duration.ofSeconds(30) : openFor;
        }
    }
}
