// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.support.ServerWebExchangeUtils;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ServerWebExchange;

/** What a caller hears when the payout API does not answer or its circuit breaker is open. */
@RestController
public class FallbackController {
    private static final Logger LOG = LoggerFactory.getLogger(FallbackController.class);
    private static final String RETRY_AFTER_SECONDS = "10";

    /** The payout may have been accepted, so the safe advice is to repeat it with the same key. */
    @RequestMapping("/fallback/payouts")
    ResponseEntity<String> payouts(ServerWebExchange exchange) {
        log(exchange);
        return unavailable("The payout service did not answer. Send the same request again with the same "
                + "Idempotency-Key; it is never paid twice.");
    }

    @RequestMapping("/fallback/reads")
    ResponseEntity<String> reads(ServerWebExchange exchange) {
        log(exchange);
        return unavailable("The payout service did not answer. Try again shortly.");
    }

    private static void log(ServerWebExchange exchange) {
        LOG.warn("The payout API gave no answer: {}", String.valueOf(
                exchange.<Throwable>getAttribute(ServerWebExchangeUtils.CIRCUITBREAKER_EXECUTION_EXCEPTION_ATTR)));
    }

    private static ResponseEntity<String> unavailable(String detail) {
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .header(HttpHeaders.RETRY_AFTER, RETRY_AFTER_SECONDS)
                .contentType(MediaType.APPLICATION_PROBLEM_JSON)
                .body(Problems.json(HttpStatus.SERVICE_UNAVAILABLE, detail));
    }
}
