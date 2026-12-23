// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway.web;

import java.util.UUID;
import java.util.regex.Pattern;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.route.Route;
import org.springframework.cloud.gateway.support.ServerWebExchangeUtils;
import org.springframework.core.Ordered;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;

import reactor.core.publisher.Mono;

/**
 * Runs before security so every answer, a 401 or a fallback included, carries X-Correlation-Id.
 * A caller's id is kept when it is short and plain; otherwise a new UUID is used. The id goes to the
 * downstream service as a request header and into one access-log line per request.
 */
@Component
public class CorrelationIdFilter implements WebFilter, Ordered {

    public static final String HEADER = "X-Correlation-Id";
    public static final String ATTRIBUTE = CorrelationIdFilter.class.getName() + ".id";

    private static final Logger access = LoggerFactory.getLogger("crewops.gateway.access");
    private static final Pattern SAFE = Pattern.compile("[A-Za-z0-9._-]{1,64}");

    @Override
    public int getOrder() {
        return Ordered.HIGHEST_PRECEDENCE;
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        String incoming = exchange.getRequest().getHeaders().getFirst(HEADER);
        String id = incoming != null && SAFE.matcher(incoming).matches() ? incoming : UUID.randomUUID().toString();
        ServerHttpRequest request = exchange.getRequest().mutate().headers(h -> h.set(HEADER, id)).build();
        ServerWebExchange mutated = exchange.mutate().request(request).build();
        mutated.getAttributes().put(ATTRIBUTE, id);
        mutated.getResponse().beforeCommit(() -> {
            mutated.getResponse().getHeaders().set(HEADER, id);
            return Mono.empty();
        });
        long start = System.nanoTime();
        return chain.filter(mutated).doFinally(signal -> log(mutated, id, start));
    }

    private static void log(ServerWebExchange exchange, String id, long start) {
        if (!access.isInfoEnabled()) {
            return;
        }
        HttpStatusCode status = exchange.getResponse().getStatusCode();
        Route route = exchange.getAttribute(ServerWebExchangeUtils.GATEWAY_ROUTE_ATTR);
        long ms = (System.nanoTime() - start) / 1_000_000;
        // Key-value pairs become JSON fields in the structured log and attributes in OTLP.
        access.atInfo().addKeyValue("correlation_id", id)
                .addKeyValue("http_method", exchange.getRequest().getMethod().name())
                .addKeyValue("url_path", exchange.getRequest().getPath().value())
                .addKeyValue("http_status", status == null ? null : status.value())
                .addKeyValue("route", route == null ? null : route.getId())
                .addKeyValue("duration_ms", ms)
                .log("{} {} status={} route={} ms={} correlation_id={}",
                        exchange.getRequest().getMethod(), exchange.getRequest().getPath().value(),
                        status == null ? "-" : status.value(), route == null ? "-" : route.getId(), ms, id);
    }
}
