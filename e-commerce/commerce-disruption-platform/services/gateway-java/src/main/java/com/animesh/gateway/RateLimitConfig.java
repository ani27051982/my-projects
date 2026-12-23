// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.net.InetSocketAddress;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.cloud.gateway.filter.ratelimit.KeyResolver;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.data.redis.connection.ReactiveRedisConnection;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

/**
 * Who a rate limit counts for. The limits themselves are in application.yml and the counters are in
 * Redis, shared by all gateway replicas. While Redis is down requests pass, and an alert fires.
 */
@Configuration
public class RateLimitConfig {
    private static final Duration PING_LIMIT = Duration.ofSeconds(1);
    private final AtomicInteger up = new AtomicInteger(1);
    private final ReactiveStringRedisTemplate redis;

    public RateLimitConfig(ReactiveStringRedisTemplate redis, MeterRegistry meters) {
        this.redis = redis;
        Gauge.builder("gateway.rate.limiter.up", up, AtomicInteger::get)
                .description("1 while the shared rate limit counters can be reached").register(meters);
    }

    /** One bucket per signed-in person, however many tokens they get. */
    @Bean
    @Primary
    KeyResolver userKey() {
        return exchange -> claim(exchange, "sub");
    }

    /** One bucket per company, because investigations cost its model budget. */
    @Bean
    KeyResolver tenantKey() {
        return exchange -> claim(exchange, "tenant_id");
    }

    private static Mono<String> claim(ServerWebExchange exchange, String name) {
        return exchange.getPrincipal().cast(JwtAuthenticationToken.class)
                .map(caller -> name + "-" + caller.getToken().getClaims().getOrDefault(name, "none"));
    }

    static String addressOf(InetSocketAddress address) {
        return address == null ? "unknown" : address.getHostString();
    }

    @Scheduled(fixedDelayString = "${gateway.limiter-check:PT5S}")
    void checkRedis() {
        up.set(Boolean.TRUE.equals(redis.execute(ReactiveRedisConnection::ping).next().map(pong -> true)
                .timeout(PING_LIMIT).onErrorReturn(false).block()) ? 1 : 0);
    }
}
