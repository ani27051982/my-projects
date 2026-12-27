// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import com.animesh.payments.payout.Payout;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.time.Instant;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.stereotype.Service;

/**
 * The contract of status webhooks: which callback URLs are accepted, what the body holds and how it
 * is signed. Header X-Corridor-Signature is "t=unixSeconds,v1=hex", where hex signs
 * "unixSeconds.body" with the merchant's secret using HMAC-SHA256.
 */
@Service
public class WebhookService {
    public static final String EVENT = "payout.finished";
    private static final Pattern INTERNAL = Pattern.compile(
            "localhost|127\\..*|10\\..*|192\\.168\\..*|169\\.254\\..*|172\\.(1[6-9]|2\\d|3[01])\\..*|0\\..*|\\[.*]"
            + "|100\\.(6[4-9]|[7-9]\\d|1[01]\\d|12[0-7])\\..*|\\d+");
    private final WebhookProperties properties;

    public WebhookService(WebhookProperties properties) {
        this.properties = properties;
    }

    /**
     * Checks a callback URL before the payout is accepted. What a name leads to can change, so
     * {@link WebhookSender} looks at the address itself before every delivery.
     */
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
        if (!properties.allowHttp() && INTERNAL.matcher(host).matches()) {
            throw new InvalidCallbackException("callbackUrl must be a public address");
        }
        List<String> allowed = properties.allowedHosts();
        if (!allowed.isEmpty() && allowed.stream().noneMatch(a -> host.equals(a) || host.endsWith("." + a))) {
            throw new InvalidCallbackException("callbackUrl host is not on the allowed list");
        }
    }

    /** What a merchant receives: the result, without the beneficiary's name or account. */
    public static Map<String, Object> body(Payout payout, Instant now) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("type", EVENT);
        body.put("payoutId", payout.getId());
        body.put("status", payout.getStatus().name());
        body.put("corridor", payout.getCorridor());
        body.put("amount", payout.getAmount());
        body.put("amountCurrency", payout.getAmountCurrency());
        body.put("failureReason", payout.getFailureReason());
        body.put("occurredAt", now);
        return body;
    }

    public static String sign(String secret, long timestamp, String body) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            byte[] digest = mac.doFinal((timestamp + "." + body).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (GeneralSecurityException error) {
            throw new IllegalStateException("Could not sign the webhook", error);
        }
    }

    public static class InvalidCallbackException extends RuntimeException {
        public InvalidCallbackException(String message) {
            super(message);
        }
    }
}
