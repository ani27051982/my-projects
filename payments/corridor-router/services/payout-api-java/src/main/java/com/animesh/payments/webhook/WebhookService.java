// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import com.animesh.payments.payout.Payout;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.security.InvalidKeyException;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Instant;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import tools.jackson.databind.ObjectMapper;

/**
 * Status webhooks. When a payout reaches a final status, an event is written to the
 * webhook_delivery table in the same database (an outbox), and {@link #dispatchDue()} sends due
 * events with an HMAC-SHA256 signature: header X-Corridor-Signature is "t=unixSeconds,v1=hex",
 * where hex signs "unixSeconds.body" with the merchant's secret.
 */
@Service
public class WebhookService {
    public static final String EVENT = "payout.finished";
    private final WebhookDeliveryRepository deliveries;
    private final WebhookProperties properties;
    private final RestClient http;
    private final ObjectMapper json;
    private final Clock clock;

    public WebhookService(WebhookDeliveryRepository deliveries, WebhookProperties properties,
            RestClient webhookRestClient, ObjectMapper json, Clock clock) {
        this.deliveries = deliveries;
        this.properties = properties;
        this.http = webhookRestClient;
        this.json = json;
        this.clock = clock;
    }

    /** Checks a callback URL before the payout is accepted. */
    public void validate(String url) {
        if (url == null) {
            return;
        }
        URI uri;
        try {
            uri = new URI(url);
        } catch (URISyntaxException error) {
            throw new InvalidCallbackException("callbackUrl is not a valid URL");
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (!scheme.equals("https") && !(scheme.equals("http") && properties.allowHttp())) {
            throw new InvalidCallbackException("callbackUrl must use https");
        }
        String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(Locale.ROOT);
        if (host.isEmpty() || uri.getUserInfo() != null) {
            throw new InvalidCallbackException("callbackUrl needs a host and no credentials");
        }
        List<String> allowed = properties.allowedHosts();
        if (!allowed.isEmpty() && allowed.stream().noneMatch(a -> host.equals(a) || host.endsWith("." + a))) {
            throw new InvalidCallbackException("callbackUrl host is not on the allowed list");
        }
    }

    public void enqueue(Payout payout) {
        if (payout.getCallbackUrl() == null) {
            return;
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("type", EVENT);
        body.put("payoutId", payout.getId());
        body.put("status", payout.getStatus().name());
        body.put("corridor", payout.getCorridor());
        body.put("amount", payout.getAmount());
        body.put("failureReason", payout.getFailureReason());
        body.put("occurredAt", clock.instant());
        deliveries.save(new WebhookDelivery(payout.getId(), payout.getMerchantId(), payout.getCallbackUrl(),
                EVENT, json.writeValueAsString(body), clock.instant()));
    }

    /** Sends every due delivery once. Called by the scheduler and by tests. */
    @Transactional
    public int dispatchDue() {
        Instant now = clock.instant();
        List<WebhookDelivery> due = deliveries.lockDue(now, 50);
        for (WebhookDelivery delivery : due) {
            send(delivery, now);
        }
        return due.size();
    }

    private void send(WebhookDelivery delivery, Instant now) {
        String secret = properties.secretFor(delivery.getMerchantId());
        long timestamp = now.getEpochSecond();
        try {
            var request = http.post().uri(delivery.getUrl()).contentType(MediaType.APPLICATION_JSON)
                    .header("X-Corridor-Event", delivery.getEventType())
                    .header("X-Corridor-Delivery", delivery.getId().toString());
            if (secret != null && !secret.isBlank()) {
                request = request.header("X-Corridor-Signature",
                        "t=" + timestamp + ",v1=" + sign(secret, timestamp, delivery.getPayload()));
            }
            request.body(delivery.getPayload()).retrieve().toBodilessEntity();
            delivery.delivered(now);
        } catch (RestClientException error) {
            delivery.failed(error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage(),
                    now, properties.initialBackoff(), properties.maxAttempts());
        }
        deliveries.save(delivery);
    }

    public static String sign(String secret, long timestamp, String body) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            byte[] digest = mac.doFinal((timestamp + "." + body).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException | InvalidKeyException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    public List<WebhookDelivery> forPayout(java.util.UUID payoutId) {
        return deliveries.findByPayoutIdOrderByCreatedAt(payoutId);
    }

    public static class InvalidCallbackException extends RuntimeException {
        public InvalidCallbackException(String message) {
            super(message);
        }
    }
}
