// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * Status webhook settings. Each merchant can have its own signing secret; signingSecret is the
 * fallback. allowedHosts, when set, limits callback hosts to those domains (and subdomains), and
 * plain http is refused unless allowHttp is on, which only local runs should use.
 */
@ConfigurationProperties("corridor.webhooks")
public record WebhookProperties(String signingSecret, Map<String, String> merchantSecrets,
        List<String> allowedHosts, boolean allowHttp, int maxAttempts, Duration initialBackoff,
        Duration timeout, int maxConcurrentPerHost, Duration pauseFor) {
    public WebhookProperties {
        merchantSecrets = merchantSecrets == null ? Map.of() : Map.copyOf(merchantSecrets);
        allowedHosts = allowedHosts == null ? List.of()
                : allowedHosts.stream().map(String::strip).filter(h -> !h.isEmpty()).toList();
        maxAttempts = maxAttempts <= 0 ? 6 : maxAttempts;
        initialBackoff = initialBackoff == null ? Duration.ofSeconds(5) : initialBackoff;
        timeout = timeout == null ? Duration.ofSeconds(3) : timeout;
        maxConcurrentPerHost = maxConcurrentPerHost <= 0 ? 5 : maxConcurrentPerHost;
        pauseFor = pauseFor == null ? Duration.ofSeconds(60) : pauseFor;
    }

    public String secretFor(String merchantId) {
        return merchantSecrets.getOrDefault(merchantId, signingSecret);
    }
}
