// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.github.benmanes.caffeine.cache.Ticker;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.EnumMap;
import java.util.Map;
import org.springframework.core.Ordered;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Mono;

/**
 * Limits what one person can send. It counts people and not network addresses, because a whole campus can
 * share one address. The counters are in memory: with several copies of the gateway each counts alone, so
 * a person can get up to that many times the limit.
 */
@Component
class PersonLimitFilter implements WebFilter, Ordered {
    private final LimitSettings limits;
    private final Ticker ticker;
    private final Cache<Key, TokenBucket> buckets;
    private final Map<Lane, Counter> refused = new EnumMap<>(Lane.class);

    PersonLimitFilter(LimitSettings limits, Ticker ticker, MeterRegistry metrics) {
        this.limits = limits;
        this.ticker = ticker;
        this.buckets = Caffeine.newBuilder().maximumSize(limits.maxPeople() * Lane.values().length)
                .expireAfterAccess(limits.forgetAfter()).ticker(ticker).build();
        for (Lane lane : Lane.values()) {
            refused.put(lane, Counter.builder("exam.gateway.refused").tag("lane", lane.name().toLowerCase())
                    .description("Requests refused because one person sent too many").register(metrics));
        }
    }

    private record Key(String person, Lane lane) { }

    /** After Spring Security, which has checked the token by then. */
    @Override
    public int getOrder() { return 0; }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getPath().value();
        if (!path.startsWith("/api/")) return chain.filter(exchange);
        Lane lane = Lane.of(request.getMethod().name(), path);
        return person(exchange).flatMap(person -> {
            int wait = buckets.get(new Key(person, lane), key -> new TokenBucket(limits.of(lane), ticker.read()))
                    .take(ticker.read());
            if (wait == 0) return chain.filter(exchange);
            refused.get(lane).increment();
            exchange.getResponse().getHeaders().set(HttpHeaders.RETRY_AFTER, String.valueOf(wait));
            return Answers.write(exchange, HttpStatus.TOO_MANY_REQUESTS, "TOO_MANY_REQUESTS",
                    "too many requests; try again in " + wait + " s");
        });
    }

    /** From the token, or from the demo headers where there are no tokens, which is on your own computer only. */
    private static Mono<String> person(ServerWebExchange exchange) {
        return exchange.getPrincipal().ofType(JwtAuthenticationToken.class)
                .map(signedIn -> signedIn.getToken().getClaimAsString("tenant_id") + "/" + signedIn.getName())
                .defaultIfEmpty(IdentityFilter.demoUser(exchange.getRequest().getHeaders()));
    }
}
