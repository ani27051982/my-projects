// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.partner.PartnerResult.Status;
import java.net.ConnectException;
import java.net.UnknownHostException;
import java.net.http.HttpConnectTimeoutException;
import java.util.Map;
import java.util.function.Supplier;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/**
 * Connector for real partners: ISO 20022 over HTTPS with mutual TLS and a signature on every
 * message. What matters most is telling "clearly not paid" from "we do not know":
 * <ul>
 * <li>The connection could not be opened, or the partner answered 401, 403 or 429: nothing was
 * accepted, so another route may be tried.</li>
 * <li>Anything that breaks after the message left, and every server error: unknown. That includes 503,
 * which a load balancer can also answer after the partner behind it took the message.</li>
 * </ul>
 */
public class HttpPartnerAdapter implements PartnerAdapter {
    static final String SIGNATURE = "X-JWS-Signature";
    private final Map<String, String> urls;
    private final RestClient send;
    private final RestClient ask;
    private final MessageSigner signer;

    public HttpPartnerAdapter(Map<String, String> urls, RestClient send, RestClient ask, MessageSigner signer) {
        this.urls = urls;
        this.send = send;
        this.ask = ask;
        this.signer = signer;
    }

    @Override
    public PartnerResult send(String partner, Pacs008Message message) {
        String url = urls.get(partner);
        if (url == null) {
            return PartnerResult.notSent("No address is set for " + partner);
        }
        return exchange(true, () -> send.post().uri(url + "/payments").contentType(MediaType.APPLICATION_XML)
                .header("Idempotency-Key", message.messageId())
                .header(SIGNATURE, signer.sign(message.xml())).body(message.xml()));
    }

    @Override
    public PartnerResult status(String partner, String messageId) {
        return exchange(false, () -> ask.get().uri(urls.get(partner) + "/payments/{id}", messageId)
                .header(SIGNATURE, signer.sign(messageId)));
    }

    @Override
    public PartnerResult cancel(String partner, String messageId) {
        return exchange(false, () -> ask.post().uri(urls.get(partner) + "/payments/{id}/cancel", messageId)
                .header(SIGNATURE, signer.sign(messageId)));
    }

    private static PartnerResult exchange(boolean sending, Supplier<RestClient.RequestHeadersSpec<?>> request) {
        long started = System.nanoTime();
        try {
            ResponseEntity<String> answer = request.get().accept(MediaType.APPLICATION_XML).retrieve()
                    .onStatus(HttpStatusCode::isError, (req, res) -> { })
                    .toEntity(String.class);
            return read(answer, sending, millis(started));
        } catch (ResourceAccessException error) {
            if (sending && neverConnected(error)) {
                return new PartnerResult(Status.SOFT_FAILED, null, "Partner unavailable: no connection",
                        millis(started));
            }
            return PartnerResult.unknown("No answer from the partner", millis(started));
        } catch (RestClientException error) {
            return PartnerResult.unknown("The partner's answer could not be read", millis(started));
        }
    }

    static PartnerResult read(ResponseEntity<String> answer, boolean sending, long latency) {
        int code = answer.getStatusCode().value();
        if (answer.getStatusCode().is2xxSuccessful()) {
            return Pacs002.parse(answer.getBody()).toResult(latency);
        }
        if (!sending) {
            return code == 404
                    ? new PartnerResult(Status.NOT_FOUND, null, "The partner never received this payment", latency)
                    : PartnerResult.unknown("Status request answered HTTP " + code, latency);
        }
        return switch (code) {
            case 401, 403, 429 -> new PartnerResult(Status.SOFT_FAILED, null,
                    "Partner unavailable: HTTP " + code, latency);
            case 400, 422 -> new PartnerResult(Status.HARD_FAILED, null, "Invalid message format", latency);
            default -> PartnerResult.unknown("Partner answered HTTP " + code, latency);
        };
    }

    /** True only when no byte of the message can have left: the connection itself failed. */
    static boolean neverConnected(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof ConnectException || cause instanceof UnknownHostException
                    || cause instanceof HttpConnectTimeoutException) {
                return true;
            }
        }
        return false;
    }

    private static long millis(long started) {
        return (System.nanoTime() - started) / 1_000_000;
    }
}
