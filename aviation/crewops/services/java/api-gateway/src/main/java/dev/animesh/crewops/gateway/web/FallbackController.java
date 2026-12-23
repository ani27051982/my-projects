// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.web;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;

import org.springframework.cloud.gateway.support.ServerWebExchangeUtils;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ServerWebExchange;

import io.github.resilience4j.circuitbreaker.CallNotPermittedException;

/**
 * Where a route's CircuitBreaker filter forwards when the call failed, timed out or the breaker is
 * open: a clear 503 the console can show, instead of a hanging request or a bare 500.
 */
@RestController
public class FallbackController {

    private static final Pattern ROUTE = Pattern.compile("[a-z0-9-]{1,40}");

    @RequestMapping("/fallback/{route}")
    public ResponseEntity<Map<String, Object>> fallback(@PathVariable String route, ServerWebExchange exchange) {
        Throwable cause = exchange.getAttribute(ServerWebExchangeUtils.CIRCUITBREAKER_EXECUTION_EXCEPTION_ATTR);
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("status", "DEGRADED");
        body.put("route", ROUTE.matcher(route).matches() ? route : "unknown");
        body.put("reason", reason(cause));
        body.put("message", "This part of CrewOps is not answering right now. Try again shortly.");
        body.put("correlation_id", exchange.getAttribute(CorrelationIdFilter.ATTRIBUTE));
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .header(HttpHeaders.RETRY_AFTER, "10")
                .contentType(MediaType.APPLICATION_JSON)
                .body(body);
    }

    static String reason(Throwable cause) {
        if (cause instanceof CallNotPermittedException) {
            return "CIRCUIT_OPEN";
        }
        if (cause instanceof TimeoutException) {
            return "TIMEOUT";
        }
        return "UPSTREAM_ERROR";
    }
}
